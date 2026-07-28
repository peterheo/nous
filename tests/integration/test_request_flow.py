"""The request gateway, against the real ASGI app and a real database
(invariants 1–3).

The assertion that matters on every rejection is *no persistent state*, not
the status code. A 400 that left a half-written task behind would be worse
than a 500.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import (
    AgentSettings,
    EmbeddingSettings,
    GrantsSettings,
    ServerSettings,
    Settings,
)
from harness.store import events, grants, tasks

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


def test_a_task_can_be_read_listed_and_cancelled(database, fake_llm):
    client = client_for(database, fake_llm)
    task_id = client.post("/task", json={"goal": "Inspect notes"}).json()["task_id"]

    assert client.get(f"/task/{task_id}").json()["task"]["status"] == "queued"
    assert [t["task_id"] for t in client.get("/tasks").json()] == [task_id]

    assert client.post(f"/task/{task_id}/cancel").status_code == 200
    assert tasks.get(database, task_id).status == "cancelled"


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
    """``tasks.create`` is reachable only from the HTTP surface, the CLI, and
    the scheduler's firing transaction. If a new caller appears — a tool, an
    ingestion adapter, a memory path — origination has stopped being closed
    and this test is the place that says so."""
    permitted = {
        "harness/api/services.py",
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
        monkeypatch.setattr(tasks, "utc_now", lambda value=now: value)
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
