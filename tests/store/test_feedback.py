"""The fix list's durable contract (DECISIONS.md 2026-08-16).

Three invariants, one test each. The row and its audit event commit together;
an unvalidated target never becomes a row; and the status lifecycle records when
a row settled without ever losing what it was about.

The escalation path is deliberately absent here — it belongs to the grants
machinery and is proved end to end in `tests/integration/`, where the forfeiture
it triggers is visible.
"""

from __future__ import annotations

import pytest

from harness.config import AgentSettings
from harness.store import events, feedback, sessions, tasks
from tests.support.crash import Crash, crash_now

BUDGETS = AgentSettings().budget_snapshot()
TRACE = "trace_feedback"


def _turn(database) -> tuple[str, str]:
    session = sessions.create(database)
    commit = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="what is the weather",
        assistant_content="check a weather app",
        trace_id=TRACE,
    )
    return session.session_id, commit.assistant_turn.turn_id


def test_the_row_and_its_event_commit_together_or_neither_does(database):
    session_id, turn_id = _turn(database)

    with pytest.raises(Crash):
        feedback.record(
            database,
            target_kind="turn",
            target_id=turn_id,
            category="bad_wording",
            note="told me to check a weather app",
            source="chat",
            trace_id=TRACE,
            after_change=crash_now,
        )

    assert feedback.list_feedback(database) == []
    assert not [
        event for event in events.list_events(database) if event.type == "feedback_recorded"
    ]

    filed = feedback.record(
        database,
        target_kind="turn",
        target_id=turn_id,
        category="bad_wording",
        note="told me to check a weather app",
        source="chat",
        trace_id=TRACE,
    )

    assert feedback.list_feedback(database) == [filed]
    assert (filed.status, filed.session_id, filed.correction_id) == ("open", session_id, None)
    (recorded,) = [
        event for event in events.list_events(database) if event.type == "feedback_recorded"
    ]
    # The note is the operator's own prose and one durable home for it is enough.
    assert recorded.payload == {
        "feedback_id": filed.feedback_id,
        "target_kind": "turn",
        "target_id": turn_id,
        "category": "bad_wording",
        "source": "chat",
    }
    assert "weather app" not in str(recorded.payload)


def test_an_unvalidated_target_or_vocabulary_never_becomes_a_row(database):
    _, turn_id = _turn(database)
    task = tasks.create(database, goal="Book a table", budgets=BUDGETS, trace_id=TRACE)

    # Equivalence class: every closed vocabulary on the row. One member each.
    for kwargs, expected in (
        ({"target_kind": "invented"}, "unknown target kind"),
        ({"category": "invented"}, "unknown category"),
        ({"source": "invented"}, "unknown source"),
        ({"note": "   "}, "must not be empty"),
    ):
        with pytest.raises(ValueError, match=expected):
            feedback.record(
                database,
                **{
                    "target_kind": "turn",
                    "target_id": turn_id,
                    "category": "other",
                    "note": "a note",
                    "source": "cli",
                    "trace_id": TRACE,
                    **kwargs,
                },
            )

    # Equivalence class: every target kind, each pointing at nothing. The FK
    # cannot catch these — the column is polymorphic — so the store must.
    for target_kind in feedback.TARGET_KINDS:
        with pytest.raises(LookupError, match="missing_target"):
            feedback.record(
                database,
                target_kind=target_kind,
                target_id="missing_target",
                category="other",
                note="a note",
                source="cli",
                trace_id=TRACE,
            )

    assert feedback.list_feedback(database) == []

    # A task target resolves its own id into the context column, so the CLI can
    # group by task without a polymorphic join.
    filed = feedback.record(
        database,
        target_kind="task",
        target_id=task.task_id,
        category="wrong_tool",
        note="searched the web instead of calling the restaurant",
        source="cli",
        trace_id=TRACE,
    )
    assert filed.task_id == task.task_id


def test_status_moves_both_ways_and_resolved_at_tracks_the_settling(database):
    _, turn_id = _turn(database)
    filed = feedback.record(
        database,
        target_kind="turn",
        target_id=turn_id,
        category="wrong_answer",
        note="wrong date",
        source="mobile",
        trace_id=TRACE,
    )

    with pytest.raises(ValueError, match="unknown status"):
        feedback.resolve(
            database,
            feedback_id=filed.feedback_id,
            status="invented",
            resolution=None,
            trace_id=TRACE,
        )
    with pytest.raises(LookupError, match="fb_missing"):
        feedback.resolve(
            database, feedback_id="fb_missing", status="fixed", resolution=None, trace_id=TRACE
        )

    fixed = feedback.resolve(
        database,
        feedback_id=filed.feedback_id,
        status="fixed",
        resolution="repaired in the router rules",
        trace_id=TRACE,
    )
    assert (fixed.status, fixed.resolution) == ("fixed", "repaired in the router rules")
    assert fixed.resolved_at is not None
    assert feedback.list_feedback(database, status="open") == []

    # A row marked fixed that turns out not to be is reopened, not duplicated —
    # so the settling timestamp has to clear with it.
    reopened = feedback.resolve(
        database, feedback_id=filed.feedback_id, status="open", resolution=None, trace_id=TRACE
    )
    assert (reopened.status, reopened.resolved_at) == ("open", None)
    assert reopened.note == filed.note
    assert [
        event.payload["status"]
        for event in events.list_events(database)
        if event.type == "feedback_resolved"
    ] == [
        "fixed",
        "open",
    ]
