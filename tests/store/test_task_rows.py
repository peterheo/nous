"""The ``tasks`` table itself: creation, the declared transition table, and
version conflicts.

Invariant 4 from ``tests/store/CLAUDE.md``: a task only ever moves along a
declared edge, and terminal is terminal, with `force_expire` the one declared
exception. Fixtures and dispatch/confirmation helpers shared with
``test_actions.py`` and ``test_task_lifecycle.py`` live in ``conftest.py``.
"""

from __future__ import annotations

import pytest

from harness.store import events, sessions, tasks
from tests.store.conftest import BUDGETS, ROUTES
from tests.support.crash import Crash, crash_now

# --------------------------------------------------------------------------
# Creation
# --------------------------------------------------------------------------


def test_create_snapshots_budgets_and_enqueues_the_first_step(database, trace_id):
    budgets = dict(BUDGETS)
    task = tasks.create(database, goal="  Inspect notes  ", budgets=budgets, trace_id=trace_id)
    budgets["max_steps"] = 999  # a later config edit must not reach a live task

    stored = tasks.get(database, task.task_id)
    assert stored.goal == "Inspect notes"
    assert stored.status == "queued"
    assert stored.pending_action_id is None
    assert stored.budgets == BUDGETS
    assert stored.spent == {
        "steps": 0,
        "tool_calls": 0,
        "failures": 0,
        "consecutive_failures": 0,
        "revisions": 0,
    }
    assert {job["kind"] for job in sessions.list_jobs(database)} == {"agent_step", "extract"}
    assert [event.type for event in events.list_events(database)] == ["task_created"]


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"goal": "   "}, "goal must not be empty"),
        ({"session_id": "sess_missing"}, "unknown session"),
    ],
)
def test_invalid_creation_is_refused_and_writes_nothing(database, trace_id, kwargs, match):
    arguments = {"goal": "Inspect", "budgets": BUDGETS, "trace_id": trace_id, **kwargs}

    with pytest.raises(ValueError, match=match):
        tasks.create(database, **arguments)

    assert tasks.list_all(database) == []
    assert events.list_events(database) == []


# --------------------------------------------------------------------------
# The transition table
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        ["planning", "running", "completed"],
        ["planning", "running", "waiting_for_tool", "running", "failed"],
        ["planning", "running", "paused", "running", "expired"],
        ["planning", "waiting_for_user", "running", "cancelled"],
    ],
)
def test_declared_paths_are_walkable_and_audited(database, task, trace_id, path):
    for status in path:
        current = tasks.transition(database, task.task_id, status, trace_id=trace_id)

    assert current.status == path[-1]
    transitions = [e for e in events.list_events(database) if e.type == "task_transition"]
    assert [event.payload["to"] for event in transitions] == path


@pytest.mark.parametrize(
    ("from_status", "to_status"),
    [
        ("queued", "running"),
        ("planning", "completed"),
        ("planning", "waiting_for_tool"),
        ("waiting_for_user", "waiting_for_tool"),
        ("paused", "completed"),
    ],
)
def test_undeclared_edges_raise_and_change_nothing(
    database, task, trace_id, from_status, to_status
):
    for status in ROUTES[from_status]:
        tasks.transition(database, task.task_id, status, trace_id=trace_id)
    before = tasks.get(database, task.task_id)
    event_count = len(events.list_events(database))

    with pytest.raises(tasks.IllegalTransition):
        tasks.transition(database, task.task_id, to_status, trace_id=trace_id)

    after = tasks.get(database, task.task_id)
    assert (after.status, after.version) == (before.status, before.version)
    assert len(events.list_events(database)) == event_count


def test_terminal_is_terminal(database, task, trace_id):
    assert all(tasks.LEGAL_TRANSITIONS[s] == frozenset() for s in tasks.TERMINAL_STATUSES)

    tasks.transition(database, task.task_id, "planning", trace_id=trace_id)
    tasks.transition(database, task.task_id, "running", trace_id=trace_id)
    tasks.transition(database, task.task_id, "completed", trace_id=trace_id)

    for status in ("running", "planning", "failed"):
        with pytest.raises(tasks.IllegalTransition):
            tasks.transition(database, task.task_id, status, trace_id=trace_id)


def test_force_expire_reaches_any_non_terminal_task_and_spares_terminal_ones(
    database, task, trace_id
):
    """§6.1 requires a deadline to expire any non-terminal task at a
    boundary, so this deliberately bypasses the transition table — bounded
    to producing only ``expired``, only from a non-terminal source."""
    expired = tasks.force_expire(database, task.task_id, trace_id=trace_id, result="deadline")

    assert (expired.status, expired.result) == ("expired", "deadline")
    transitions = [e for e in events.list_events(database) if e.type == "task_transition"]
    assert transitions[-1].payload == {"from": "queued", "to": "expired"}

    other = tasks.create(database, goal="Other", budgets=BUDGETS, trace_id=trace_id)
    tasks.transition(database, other.task_id, "cancelled", trace_id=trace_id)
    unchanged = tasks.force_expire(database, other.task_id, trace_id=trace_id, result="deadline")
    assert (unchanged.status, unchanged.result) == ("cancelled", None)


def test_a_transition_is_atomic_with_its_event(database, task, trace_id):
    with pytest.raises(Crash):
        tasks.transition(
            database, task.task_id, "planning", trace_id=trace_id, after_update=crash_now
        )

    unchanged = tasks.get(database, task.task_id)
    assert (unchanged.status, unchanged.version) == ("queued", task.version)
    assert [event.type for event in events.list_events(database)] == ["task_created"]


def test_a_stale_version_is_absorbed_by_one_bounded_retry(database, task, trace_id):
    """Unlike a turn commit, a transition carries no generated payload, so
    losing a version race means only that it was read a moment too early."""
    tasks.transition(database, task.task_id, "planning", trace_id=trace_id)

    moved = tasks.transition(
        database, task.task_id, "running", trace_id=trace_id, expected_version=task.version
    )

    assert moved.status == "running"
    transitions = [e for e in events.list_events(database) if e.type == "task_transition"]
    assert [event.payload["to"] for event in transitions] == ["planning", "running"]


def test_the_retry_does_not_launder_an_illegal_transition(database, task, trace_id):
    """Refreshing the version re-checks the edge, not just the number."""
    tasks.transition(database, task.task_id, "cancelled", trace_id=trace_id)

    with pytest.raises(tasks.IllegalTransition):
        tasks.transition(
            database, task.task_id, "running", trace_id=trace_id, expected_version=task.version
        )

    assert tasks.get(database, task.task_id).status == "cancelled"
