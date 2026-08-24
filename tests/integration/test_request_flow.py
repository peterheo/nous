"""The request gateway, against the real ASGI app and a real database
(invariants 1–3).

The assertion that matters on every rejection is *no persistent state*, not
the status code. A 400 that left a half-written task behind would be worse
than a 500.
"""

from __future__ import annotations

import ast
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.api.dependencies import COMPANION_ROUTES, require_operator_context
from harness.config import (
    AgentSettings,
    EmbeddingSettings,
    GrantsSettings,
    InitiativeSettings,
    ServerSettings,
    Settings,
)
from harness.store import events, grants, initiative, memories, sessions, tasks

HARNESS = Path(__file__).resolve().parents[2] / "harness"


def client_for(database, fake_llm, **overrides):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        agent=AgentSettings(enabled=True),
        **overrides,
    )
    return TestClient(create_app(settings=settings, database=database, llm=fake_llm))


def test_a_valid_request_creates_exactly_one_task(database, fake_llm):
    client = client_for(database, fake_llm)

    response = client.post("/task", json={"goal": "Inspect notes"})

    assert response.status_code == 200
    task_id = response.json()["task_id"]
    assert [task.task_id for task in tasks.list_all(database)] == [task_id]
    assert tasks.get(database, task_id).status == "queued"
    assert [e.type for e in events.list_events(database) if e.type == "task_created"]


@pytest.mark.parametrize(
    "body",
    [
        {},  # no goal
        {"goal": ""},
        {"goal": "   "},
        {"goal": None},
        {"goal": ["not", "a", "string"]},
    ],
)
def test_an_invalid_request_creates_no_persistent_state(database, fake_llm, body):
    client = client_for(database, fake_llm)

    response = client.post("/task", json=body)

    assert response.status_code >= 400
    assert tasks.list_all(database) == []
    assert events.list_events(database) == []


def test_the_disabled_agent_surface_refuses_and_writes_nothing(database, fake_llm):
    """The switch is the authority, not the caller's intent."""
    settings = Settings(embeddings=EmbeddingSettings(dimension=8))
    client = TestClient(create_app(settings=settings, database=database, llm=fake_llm))

    response = client.post("/task", json={"goal": "Inspect notes"})

    assert response.status_code == 403
    assert tasks.list_all(database) == []
    assert events.list_events(database) == []


def test_lan_exposure_without_a_valid_bearer_token_is_denied(database, fake_llm):
    """Loopback is trusted; anything else must present the token."""
    client = client_for(
        database, fake_llm, server=ServerSettings(host="0.0.0.0", bearer_token="right-token")
    )

    for headers in ({}, {"authorization": "Bearer wrong-token"}, {"authorization": "garbage"}):
        response = client.post("/task", json={"goal": "Inspect"}, headers=headers)
        assert response.status_code == 401

    assert tasks.list_all(database) == []
    assert events.list_events(database) == []

    accepted = client.post(
        "/task", json={"goal": "Inspect"}, headers={"authorization": "Bearer right-token"}
    )
    assert accepted.status_code == 200


def test_always_mode_enforces_the_token_on_a_localhost_bind(database, fake_llm):
    """`require_bearer = "always"` is what closes the tailscale-serve bypass:
    the M2 rule keyed enforcement to the bind address, and `tailscale serve`
    proxies tailnet traffic *to* the localhost bind (BUILD_SPEC_MOBILE §6.1)."""
    client = client_for(
        database,
        fake_llm,
        server=ServerSettings(
            host="127.0.0.1", require_bearer="always", bearer_token="right-token"
        ),
    )

    for headers in (
        {},
        {"authorization": "Bearer wrong-token"},
        {"authorization": "Bearer right-toke"},  # a prefix must not pass
        {"authorization": "right-token"},
    ):
        assert client.get("/health", headers=headers).status_code == 401
        assert client.post("/task", json={"goal": "Inspect"}, headers=headers).status_code == 401

    assert tasks.list_all(database) == []
    assert events.list_events(database) == []

    accepted = client.post(
        "/task", json={"goal": "Inspect"}, headers={"authorization": "Bearer right-token"}
    )
    assert accepted.status_code == 200


def test_auto_mode_leaves_a_localhost_deploy_exactly_as_it_was(database, fake_llm):
    """The golden: the shipped default changes nothing for today's deploys.

    No companion token can exist under `"auto"` — startup validation refuses
    the combination — so classing has nothing to decide and every route
    answers an unauthenticated loopback caller as it did before MB1.
    """
    client = client_for(database, fake_llm, server=ServerSettings(host="127.0.0.1"))

    assert client.get("/health").status_code == 200
    assert client.post("/task", json={"goal": "Inspect"}).status_code == 200
    assert client.get("/tasks").status_code == 200
    assert client.get("/memory").status_code == 200
    # A management surface answers from its own feature gate, not from auth.
    assert client.get("/mcp/servers").status_code == 409


def test_sessions_lists_what_can_be_resumed_and_caps_the_limit(database, fake_llm):
    """`GET /sessions` (BUILD_SPEC_MOBILE §5.2): the wire shape and the cap.

    Ordering and title derivation are pinned in `tests/store/`; what this
    layer owns is that the route is wired to that listing and that a client
    cannot ask for an unbounded page.
    """
    client = client_for(database, fake_llm)
    first = sessions.create(database)
    second = sessions.create(database)

    listed = client.get("/sessions").json()

    assert [entry["session_id"] for entry in listed] == [second.session_id, first.session_id]
    assert set(listed[0]) == {"session_id", "created_at", "updated_at", "title"}
    assert len(client.get("/sessions", params={"limit": 1}).json()) == 1
    assert client.get("/sessions", params={"limit": 101}).status_code == 422
    assert client.get("/sessions", params={"limit": 0}).status_code == 422


def test_overview_counts_without_shipping_the_corpus(database, fake_llm):
    """`GET /overview`: counts, not rows, and operator-only.

    The banner and `/status` need tool/memory/task counts cheaply; this proves
    the route answers with the exact key set, that its memory count agrees
    with `memories.list_current` rather than a drifted second WHERE clause,
    that its task count excludes terminal statuses, and that the route was
    never added to the companion allowlist.
    """
    client = client_for(database, fake_llm)
    memories.write_candidate(
        database,
        subject_key="project.alpha.database",
        value="Postgres 16",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="Postgres 16",
        source_event_id=None,
        session_id=None,
        trace_id="trace_overview",
    )
    client.post("/task", json={"goal": "Inspect notes"})

    response = client.get("/overview")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"tools", "memory", "tasks"}
    assert set(body["tools"]) == {"builtin", "external"}
    assert set(body["memory"]) == {
        "facts",
        "core_tokens",
        "core_budget_tokens",
        "core_pending_review",
    }
    assert set(body["tasks"]) == {"active", "total"}
    assert body["memory"]["facts"] == len(memories.list_current(database))
    assert body["tasks"]["total"] == 1
    assert body["tasks"]["active"] == 1
    assert ("GET", "/overview") not in COMPANION_ROUTES


def test_a_second_client_writing_one_session_loses_cleanly(database, fake_llm):
    """Multi-device resume makes concurrent writes to one session reachable.

    No new behavior: the §5.1 optimistic lock already refuses a commit built
    on a transcript version the generation did not observe. This pins that
    the refusal stays a clean 409 with nothing half-written, because MB2 is
    what makes two clients ordinary rather than hypothetical.
    """

    class WritesDuringGeneration(type(fake_llm)):
        """A second device committing a turn while the first one generates."""

        def __init__(self, database, session_id):
            super().__init__(dimension=8)
            self._database = database
            self._session_id = session_id
            self.add_chat("", "an answer")

        async def chat(self, messages):
            current = sessions.get(self._database, self._session_id)
            sessions.commit_turn(
                self._database,
                session_id=self._session_id,
                expected_version=current.version,
                user_content="from the other device",
                assistant_content="answered there",
                trace_id="trace_other",
            )
            return await super().chat(messages)

    session = sessions.create(database)
    racing = WritesDuringGeneration(database, session.session_id)
    client = client_for(database, racing)

    response = client.post("/chat", json={"message": "hello", "session_id": session.session_id})

    assert response.status_code == 409
    # The loser wrote nothing: the transcript holds the other device's pair only.
    turns = sessions.list_turns(database, session.session_id)
    assert [turn.content for turn in turns] == ["from the other device", "answered there"]


def test_a_task_can_be_read_listed_and_cancelled(database, fake_llm):
    client = client_for(database, fake_llm)
    task_id = client.post("/task", json={"goal": "Inspect notes"}).json()["task_id"]

    assert client.get(f"/task/{task_id}").json()["task"]["status"] == "queued"
    assert [t["task_id"] for t in client.get("/tasks").json()] == [task_id]

    assert client.post(f"/task/{task_id}/cancel").status_code == 200
    assert tasks.get(database, task_id).status == "cancelled"


def test_a_task_session_resumes_the_last_conversation_only_when_asked(database, fake_llm):
    """Continuity across shell restarts, without changing the default."""
    client = client_for(database, fake_llm)

    first = client.post("/task-session").json()
    assert first["resumed"] is False

    # The default still mints a fresh conversation, so nothing silently inherits.
    assert client.post("/task-session").json()["session_id"] != first["session_id"]

    resumed = client.post("/task-session", json={"resume": True}).json()
    assert resumed["resumed"] is True

    # Resuming twice is stable: it is a lookup, not a new conversation each time.
    assert client.post("/task-session", json={"resume": True}).json() == resumed


def test_resuming_with_no_prior_conversation_creates_one(database, fake_llm):
    client = client_for(database, fake_llm)

    response = client.post("/task-session", json={"resume": True}).json()

    assert response["resumed"] is False
    assert sessions.get(database, response["session_id"]).turn_count == 0


def test_an_unknown_task_id_is_a_404_not_a_crash(database, fake_llm):
    client = client_for(database, fake_llm)

    assert client.get("/task/task_missing").status_code == 404
    assert client.post("/task/task_missing/cancel").status_code == 404


def test_a_request_declaring_a_tool_execution_context_cannot_confirm(database, fake_llm):
    """The operator surface is closed to anything running as a tool. This is
    defence in depth behind the egress private-IP denial, kept attached so
    it is already in place if such a component is ever added."""
    client = client_for(database, fake_llm)
    task_id = client.post("/task", json={"goal": "Inspect notes"}).json()["task_id"]

    response = client.post(
        f"/task/{task_id}/confirm",
        json={"action_id": "action_x"},
        headers={"x-nous-tool-execution": "1"},
    )

    assert response.status_code == 403
    assert not [e for e in events.list_events(database) if e.type == "confirmation_granted"]


def test_task_origination_is_a_closed_surface():
    """``tasks.create`` is reachable only from the HTTP surface, the CLI, the
    chat turn, and the scheduler's firing transaction. If a new caller appears
    — a tool, an ingestion adapter, a memory path — origination has stopped
    being closed and this test is the place that says so.

    The chat turn joined this set on 2026-08-09 (DECISIONS.md) and is the one
    entry where a model influences whether origination happens. What keeps it
    inside the rule is that the model cannot influence *what* is originated:
    the control schema has no goal field and the stored goal is the user's
    message, pinned by ``test_chat_origination``. Adding a goal field there
    would make this entry a genuine fourth authority rather than a shortcut
    around retyping, so the two tests are a pair — do not weaken one alone.
    """
    permitted = {
        "harness/api/services.py",
        "harness/chat/turn.py",
        "harness/api/routers/tasks.py",
        "harness/cli/task.py",
        "harness/store/schedules.py",
        "harness/store/tasks.py",
    }
    callers: set[str] = set()

    for path in HARNESS.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            qualified = (
                f"{function.value.id}.{function.attr}"
                if isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name)
                else None
            )
            if qualified == "tasks.create":
                callers.add(str(path.relative_to(HARNESS.parent)))

    assert callers <= permitted, f"unexpected task originator: {sorted(callers - permitted)}"


def test_grant_evidence_surface_is_operator_only_inert_and_value_opaque(
    database, fake_llm, monkeypatch
):
    """M35's surface reports evidence and records corrections; it cannot
    create authority, and a model-reachable tool context cannot call it."""

    action_ids = []
    for day in (10, 11):
        now = f"2026-07-{day}T00:00:00Z"
        for module in ("tasks", "plans", "actions"):
            monkeypatch.setattr(f"harness.store.{module}.utc_now", lambda value=now: value)
        task = tasks.create(
            database,
            goal="List the calendar",
            budgets=AgentSettings().budget_snapshot(),
            trace_id="trace_grants",
        )
        tasks.transition(database, task.task_id, "planning", trace_id="trace_grants")
        tasks.commit_plan(
            database,
            task.task_id,
            [
                {
                    "description": "List",
                    "tools": ["mcp.gcal.list_events"],
                    "completion_criteria": [],
                }
            ],
            trace_id="trace_grants",
        )
        action = tasks.dispatch_action(
            database,
            task_id=task.task_id,
            step_id=tasks.active_step(database, task.task_id).step_id,
            tool_id="mcp.gcal.list_events",
            arguments={"calendar_id": "private-project-atlas"},
            idempotency_key=f"idem_{task.task_id}",
            requires_confirmation=True,
            trace_id="trace_grants",
        )
        tasks.confirm_action(database, task.task_id, action.action_id, trace_id="trace_grants")
        tasks.complete_action(
            database,
            action.action_id,
            receipt={"ok": True, "output": {}},
            ok=True,
            trace_id="trace_grants",
        )
        action_ids.append(action.action_id)

    client = client_for(
        database,
        fake_llm,
        grants=GrantsSettings(eligibility_min_clean=2, eligibility_min_days=1),
    )
    tool_headers = {"x-nous-tool-execution": "1"}

    assert client.get("/grants/eligibility", headers=tool_headers).status_code == 403
    assert (
        client.post(
            "/grants/corrections",
            json={"action_id": action_ids[-1], "kind": "undo"},
            headers=tool_headers,
        ).status_code
        == 403
    )
    assert grants.list_corrections(database) == []

    report = client.get("/grants/eligibility")
    assert report.status_code == 200
    body = report.json()
    eligible = [row for row in body["pairs"] if row["eligible"]]
    assert [(row["tool_id"], row["clean"], row["span_days"]) for row in eligible] == [
        ("mcp.gcal.list_events", 2, 1.0)
    ]
    assert "private-project-atlas" not in str(body)
    assert all("arguments" not in row for row in body["pairs"])
    assert grants.list_grants(database) == []
    assert not [
        event
        for event in events.list_events(database)
        if event.type in {"grant_created", "grant_matched"}
    ]

    corrected = client.post(
        "/grants/corrections", json={"action_id": action_ids[-1], "kind": "undo"}
    )
    assert corrected.status_code == 200
    assert [row.kind for row in grants.list_corrections(database)] == ["undo"]


async def test_initiative_management_is_operator_only_and_dormant_is_inert(database, fake_llm):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        agent=AgentSettings(enabled=True),
        initiative=InitiativeSettings(enabled=False),
    )
    app = create_app(settings=settings, database=database, llm=fake_llm)

    guarded_paths = {
        "/initiative",
        "/initiative/classes",
        "/initiative/classes/{class_id}/mute",
        "/initiative/classes/{class_id}/unmute",
        "/initiative/classes/{class_id}/retire",
        "/initiative/mute",
        "/initiative/unmute",
        "/initiative/inbox",
        "/initiative/inbox/{message_id}/read",
    }
    included_routes = [
        route
        for included in app.routes
        for route in getattr(getattr(included, "original_router", None), "routes", ())
    ]
    routes = {route.path: route for route in included_routes if route.path in guarded_paths}
    assert set(routes) == guarded_paths
    assert all(
        any(
            dependency.call is require_operator_context
            for dependency in route.dependant.dependencies
        )
        for route in routes.values()
    )

    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/initiative",
            "headers": [(b"x-nous-tool-execution", b"1")],
        }
    )
    with pytest.raises(HTTPException, match="tool execution context"):
        require_operator_context(request)

    async def allow_operator_context() -> None:
        return None

    # Exercise the route behavior without entering Starlette's sync-dependency
    # worker-thread path; the guard itself and every route attachment are
    # asserted directly above.
    app.dependency_overrides[require_operator_context] = allow_operator_context
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        ratified = await client.post(
            "/initiative/classes",
            json={
                "class_id": "deadline_warning",
                "daily_budget": 2,
                "priority": "timely",
            },
        )
        assert ratified.status_code == 200
        assert ratified.json()["contract"]["class_id"] == "deadline_warning"
        muted = await client.post("/initiative/classes/deadline_warning/mute")
        assert muted.json()["status"] == "muted"
        unmuted = await client.post("/initiative/classes/deadline_warning/unmute")
        assert unmuted.json()["status"] == "active"
        assert (await client.post("/initiative/mute")).json() == {"global_muted": True}
        assert (await client.get("/initiative/inbox")).json() == []
        retired = await client.post("/initiative/classes/deadline_warning/retire")
        assert retired.json()["status"] == "retired"

    assert initiative.list_messages(database) == []
