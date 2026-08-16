"""The fix list, wired through the real app (DECISIONS.md 2026-08-16).

Two things are proved here and nowhere else: that escalation reaches the Phase 9
forfeiture machinery from the API, and that a feedback note never reaches the
model. The store's own contract is proved in `tests/store/test_feedback.py`; this
layer only shows it is connected.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import AgentSettings, EmbeddingSettings, GrantsSettings, Settings
from harness.grants import shapes
from harness.store import events, feedback, grants, sessions, tasks

BUDGETS = AgentSettings().budget_snapshot()
TRACE = "trace_feedback_flow"
CALENDAR = "mcp.gcal.list_events"
ARGUMENTS = {"calendar_id": "primary"}


def client_for(database, fake_llm, **overrides):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        agent=AgentSettings(enabled=True),
        **overrides,
    )
    return TestClient(create_app(settings=settings, database=database, llm=fake_llm))


def _completed_action(database) -> str:
    task = tasks.create(database, goal="Read the calendar", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Look", "tools": [CALENDAR], "completion_criteria": []}],
        trace_id=TRACE,
    )
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=tasks.active_step(database, task.task_id).step_id,
        tool_id=CALENDAR,
        arguments=ARGUMENTS,
        idempotency_key=f"idem_{task.task_id}",
        requires_confirmation=True,
        trace_id=TRACE,
    )
    tasks.confirm_action(database, task.task_id, action.action_id, trace_id=TRACE)
    tasks.complete_action(
        database, action.action_id, receipt={"ok": True, "output": {}}, ok=True, trace_id=TRACE
    )
    return action.action_id


def test_escalating_a_filed_action_forfeits_the_grant_it_ran_under(database, fake_llm):
    client = client_for(database, fake_llm, grants=GrantsSettings(enabled=True))
    action_id = _completed_action(database)
    grant = grants.create_grant(
        database,
        tool_id=CALENDAR,
        shape=shapes.exact_shape(ARGUMENTS),
        daily_budget=5,
        evidence_snapshot={"clean": 30, "span_days": 14},
        trace_id=TRACE,
    )
    # The usage row is the link forfeiture follows, so it is written directly:
    # this test is about escalation, not about re-proving the standing path.
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO grant_usage (action_id, grant_id, day, created_at) VALUES (?, ?, ?, ?)",
            (action_id, grant.grant_id, "2026-08-16", "2026-08-16T09:00:00Z"),
        )
        connection.commit()

    filed = client.post(
        "/feedback",
        json={
            "target_kind": "action",
            "target_id": action_id,
            "category": "wrong_tool",
            "note": "listed the wrong calendar",
            "source": "mobile",
        },
    )
    assert filed.status_code == 200
    feedback_id = filed.json()["feedback_id"]
    # Filing alone costs nothing: that is what makes the loop usable.
    assert grants.get_grant(database, grant.grant_id).status == "active"
    assert grants.list_corrections(database) == []

    escalated = client.post(f"/feedback/{feedback_id}/escalate")

    assert escalated.status_code == 200
    correction_id = escalated.json()["correction"]["correction_id"]
    suspended = grants.get_grant(database, grant.grant_id)
    assert (suspended.status, suspended.suspended_reason) == ("suspended", "correction")
    assert feedback.get(database, feedback_id).correction_id == correction_id
    # Escalating twice would subtract the same evidence twice.
    assert client.post(f"/feedback/{feedback_id}/escalate").status_code == 409


def test_only_an_action_can_be_escalated_and_the_refusal_names_why(database, fake_llm):
    client = client_for(database, fake_llm, grants=GrantsSettings(enabled=True))
    session = sessions.create(database)
    commit = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="when is my flight",
        assistant_content="tomorrow at nine",
        trace_id=TRACE,
    )
    filed = client.post(
        "/feedback",
        json={
            "target_kind": "turn",
            "target_id": commit.assistant_turn.turn_id,
            "category": "wrong_answer",
            "note": "the flight is on thursday",
            "source": "chat",
        },
    )

    refused = client.post(f"/feedback/{filed.json()['feedback_id']}/escalate")

    assert refused.status_code == 422
    assert "no dispatch" in refused.json()["detail"]
    assert grants.list_corrections(database) == []
    assert client.post("/feedback/fb_missing/escalate").status_code == 404


def test_a_note_carrying_a_secret_is_refused_and_leaves_nothing_behind(database, fake_llm):
    """The note is human free text reaching durable storage, so it is a sink.

    The likeliest way a credential lands here is honest: pasting the request
    that failed, into the box that asks what went wrong.
    """
    client = client_for(database, fake_llm)
    session = sessions.create(database)
    commit = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="call the api",
        assistant_content="done",
        trace_id=TRACE,
    )

    refused = client.post(
        "/feedback",
        json={
            "target_kind": "turn",
            "target_id": commit.assistant_turn.turn_id,
            "category": "crash",
            "note": "it failed with Authorization: Bearer sk-live-9d8f7a6b5c4e3d2f1a0b",
            "source": "chat",
        },
    )

    assert refused.status_code == 400
    assert feedback.list_feedback(database) == []
    assert [event.type for event in events.list_events(database) if event.type == "secret_rejected"]


def test_a_feedback_note_never_reaches_the_model(database, fake_llm):
    """§6.5's opacity idiom, applied to the fix list.

    A system that can read its own defect log can argue with it, and the note is
    the operator talking *about* the assistant rather than *to* it. The readout
    is the CLI and the exported file; nothing assembles it into context.
    """
    client = client_for(database, fake_llm)
    fake_llm.add_structured("control", {"action": "respond", "response": "Understood."})
    fake_llm.add_chat("", "Understood.")
    session_id = client.post("/chat", json={"message": "hello"}).json()["session_id"]
    turn_id = client.post("/chat", json={"session_id": session_id, "message": "and the weather?"})
    secret_note = "zebrafish-marmalade-defect"

    client.post(
        "/feedback",
        json={
            "target_kind": "turn",
            "target_id": turn_id.json()["turn_id"],
            "category": "bad_wording",
            "note": secret_note,
            "source": "chat",
        },
    )
    fake_llm.chat_calls.clear()
    fake_llm.structured_calls.clear()
    client.post("/chat", json={"session_id": session_id, "message": "anything else?"})

    sent = str(fake_llm.chat_calls) + str(fake_llm.structured_calls)
    assert sent  # the turn really did call the model
    assert secret_note not in sent
