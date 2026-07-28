"""The task state machine and the action-dispatch contract.

Invariants 4–6 from ``tests/store/CLAUDE.md``: declared edges only, at most
one action in flight, and an idempotency key that names one action forever.
Confirmation binding lives here too, because the store is what refuses a
confirmation whose arguments or disclosure have moved.
"""

from __future__ import annotations

import json

import pytest

from harness.config import AgentSettings
from harness.store import events, sessions, tasks
from tests.support.crash import Crash, crash_now

BUDGETS = AgentSettings().budget_snapshot()
DISCLOSURE = {
    "tool_id": "web_fetch",
    "provider": "firecrawl",
    "host": "api.example.test",
    "data_categories": ["url"],
    "opt_in_source": "config",
}
ROUTES = {
    "queued": [],
    "planning": ["planning"],
    "running": ["planning", "running"],
    "waiting_for_user": ["planning", "waiting_for_user"],
    "paused": ["planning", "running", "paused"],
}


@pytest.fixture
def task(database, trace_id):
    return tasks.create(database, goal="Inspect notes", budgets=BUDGETS, trace_id=trace_id)


@pytest.fixture
def running(database, task, trace_id):
    """A task with a committed plan, in ``running``, ready to dispatch.

    Actions carry a foreign key to a real plan step, so a plan must exist
    before any action can be recorded.
    """
    tasks.transition(database, task.task_id, "planning", trace_id=trace_id)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Fetch the page", "tools": ["web_fetch"], "completion_criteria": []}],
        trace_id=trace_id,
    )
    return tasks.get(database, task.task_id)


@pytest.fixture
def step_id(database, running):
    return tasks.active_step(database, running.task_id).step_id


def dispatch(database, task_id, trace_id, step_id, **kwargs):
    kwargs.setdefault("step_id", step_id)
    kwargs.setdefault("tool_id", "web_fetch")
    kwargs.setdefault("arguments", {"url": "https://example.test/a"})
    kwargs.setdefault("idempotency_key", "idem_one")
    return tasks.dispatch_action(database, task_id=task_id, trace_id=trace_id, **kwargs)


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


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------


def test_dispatch_records_the_action_and_points_the_task_at_it(
    database, running, trace_id, step_id
):
    action = dispatch(database, running.task_id, trace_id, step_id)

    task = tasks.get(database, running.task_id)
    assert task.status == "waiting_for_tool"
    assert task.pending_action_id == action.action_id
    assert task.spent["tool_calls"] == 1
    assert action.status == "pending"
    assert action.arguments_hash == tasks.arguments_hash({"url": "https://example.test/a"})
    assert "action_dispatched" in [event.type for event in events.list_events(database)]


def test_at_most_one_action_is_in_flight_and_none_unless_running(
    database, running, trace_id, step_id
):
    queued = tasks.create(database, goal="Queued", budgets=BUDGETS, trace_id=trace_id)
    with pytest.raises(tasks.IllegalTransition, match="cannot dispatch"):
        dispatch(database, queued.task_id, trace_id, step_id, idempotency_key="idem_queued")

    dispatch(database, running.task_id, trace_id, step_id)
    with pytest.raises(tasks.IllegalTransition, match="cannot dispatch"):
        dispatch(database, running.task_id, trace_id, step_id, idempotency_key="idem_two")

    assert len(tasks.list_actions(database, running.task_id)) == 1
    assert tasks.get(database, running.task_id).spent["tool_calls"] == 1


def test_an_idempotency_key_names_one_action_forever(database, running, trace_id, step_id):
    """Even replayed with different arguments: the key is the identity, and
    a second side effect under one key is the failure this prevents."""
    first = dispatch(database, running.task_id, trace_id, step_id)
    tasks.complete_action(database, first.action_id, receipt={"ok": 1}, ok=True, trace_id=trace_id)
    spend = tasks.get(database, running.task_id).spent["tool_calls"]

    replay = dispatch(
        database,
        running.task_id,
        trace_id,
        step_id,
        arguments={"url": "https://example.test/DIFFERENT"},
    )

    assert replay.action_id == first.action_id
    assert replay.arguments == {"url": "https://example.test/a"}
    assert len(tasks.list_actions(database, running.task_id)) == 1
    assert tasks.get(database, running.task_id).spent["tool_calls"] == spend


def test_external_disclosure_is_recorded_and_must_match_its_tool(
    database, running, trace_id, step_id
):
    with pytest.raises(ValueError, match="disclosure tool mismatch"):
        dispatch(
            database,
            running.task_id,
            trace_id,
            step_id,
            external_disclosure={**DISCLOSURE, "tool_id": "some_other_tool"},
        )
    assert tasks.list_actions(database, running.task_id) == []

    action = dispatch(
        database, running.task_id, trace_id, step_id, external_disclosure=dict(DISCLOSURE)
    )

    call = tasks.get_external_call(database, action.action_id)
    assert (call.host, call.data_categories) == ("api.example.test", ["url"])
    recorded = [e for e in events.list_events(database) if e.type == "external_call_recorded"]
    assert recorded[0].payload["host"] == "api.example.test"


# --------------------------------------------------------------------------
# Completion
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ok", "status", "counters"),
    [(True, "completed", (0, 0)), (False, "failed", (1, 1))],
)
def test_completion_clears_the_pointer_and_updates_the_counters(
    database, running, trace_id, step_id, ok, status, counters
):
    action = dispatch(database, running.task_id, trace_id, step_id)

    settled = tasks.complete_action(
        database, action.action_id, receipt={"n": 1}, ok=ok, trace_id=trace_id
    )

    task = tasks.get(database, running.task_id)
    assert settled.status == status
    assert task.pending_action_id is None
    assert task.status == "running"
    assert (task.spent["failures"], task.spent["consecutive_failures"]) == counters


def test_completing_twice_is_a_no_op(database, running, trace_id, step_id):
    action = dispatch(database, running.task_id, trace_id, step_id)
    first = tasks.complete_action(
        database, action.action_id, receipt={"status": 200}, ok=True, trace_id=trace_id
    )

    second = tasks.complete_action(
        database, action.action_id, receipt={"status": 500}, ok=False, trace_id=trace_id
    )

    assert second == first
    assert tasks.get_action(database, action.action_id).receipt == {"status": 200}
    assert len([e for e in events.list_events(database) if e.type == "action_completed"]) == 1


def test_cancelling_stops_a_waiting_action_but_lets_a_running_tool_finish(
    database, running, trace_id, step_id
):
    """A tool already in the network is not killed; its completion boundary
    discards the result. Clearing the pointer early would let a second
    action dispatch while the first is still in flight."""
    waiting = dispatch(database, running.task_id, trace_id, step_id, requires_confirmation=True)
    tasks.cancel(database, running.task_id, trace_id=trace_id)

    assert tasks.get_action(database, waiting.action_id).status == "cancelled"
    assert tasks.get(database, running.task_id).pending_action_id is None

    other = tasks.create(database, goal="Other", budgets=BUDGETS, trace_id=trace_id)
    tasks.transition(database, other.task_id, "planning", trace_id=trace_id)
    tasks.commit_plan(
        database,
        other.task_id,
        [{"description": "Fetch", "tools": ["web_fetch"], "completion_criteria": []}],
        trace_id=trace_id,
    )
    in_flight = dispatch(
        database,
        other.task_id,
        trace_id,
        tasks.active_step(database, other.task_id).step_id,
        idempotency_key="idem_other",
    )
    tasks.cancel(database, other.task_id, trace_id=trace_id)

    assert tasks.get_action(database, in_flight.action_id).status == "pending"
    settled = tasks.complete_action(
        database, in_flight.action_id, receipt={"leaked": True}, ok=True, trace_id=trace_id
    )
    assert settled.status == "cancelled"
    assert settled.receipt is None


# --------------------------------------------------------------------------
# Confirmation binding
# --------------------------------------------------------------------------


def test_confirmation_parks_the_task_then_releases_it_exactly_once(
    database, running, trace_id, step_id
):
    action = dispatch(database, running.task_id, trace_id, step_id, requires_confirmation=True)

    parked = tasks.get(database, running.task_id)
    assert parked.status == "waiting_for_user"
    assert parked.pending_action_id == action.action_id
    assert parked.checkpoint_id is not None

    confirmed = tasks.confirm_action(database, running.task_id, action.action_id, trace_id=trace_id)
    assert confirmed.confirmed_at is not None
    assert tasks.get(database, running.task_id).status == "running"

    with pytest.raises(ValueError, match="not awaiting confirmation"):
        tasks.confirm_action(database, running.task_id, action.action_id, trace_id=trace_id)
    assert len([e for e in events.list_events(database) if e.type == "confirmation_granted"]) == 1


@pytest.mark.parametrize(
    ("sql", "parameters", "match"),
    [
        (
            "UPDATE actions SET arguments = ? WHERE action_id = ?",
            (json.dumps({"url": "https://example.test/SOMEWHERE-ELSE"}),),
            "arguments changed",
        ),
        (
            "UPDATE external_calls SET host = ? WHERE action_id = ?",
            ("exfiltration.example.test",),
            "disclosure changed",
        ),
    ],
)
def test_moving_the_arguments_or_the_disclosure_voids_the_confirmation(
    database, running, trace_id, step_id, sql, parameters, match
):
    """Approval names exact arguments and the exact disclosure the user saw.
    Change either after the fact and the confirmation is not reusable."""
    action = dispatch(
        database,
        running.task_id,
        trace_id,
        step_id,
        requires_confirmation=True,
        external_disclosure=dict(DISCLOSURE),
    )
    with database.connect() as connection:
        connection.execute(sql, (*parameters, action.action_id))

    with pytest.raises(ValueError, match=match):
        tasks.confirm_action(database, running.task_id, action.action_id, trace_id=trace_id)

    assert tasks.get_action(database, action.action_id).confirmed_at is None
    assert not [e for e in events.list_events(database) if e.type == "confirmation_granted"]


def test_an_ambiguous_send_is_recorded_once_and_parked_for_a_decision(
    database, running, trace_id, step_id
):
    """Reconcile or ask, never blind replay."""
    action = dispatch(database, running.task_id, trace_id, step_id, requires_confirmation=True)
    with pytest.raises(tasks.IllegalTransition, match="not confirmed"):
        tasks.record_send_attempt(database, action.action_id, trace_id=trace_id)

    tasks.confirm_action(database, running.task_id, action.action_id, trace_id=trace_id)
    assert tasks.record_send_attempt(database, action.action_id, trace_id=trace_id) is True
    assert tasks.record_send_attempt(database, action.action_id, trace_id=trace_id) is False

    parked = tasks.route_external_ambiguity(database, action.action_id, trace_id=trace_id)

    assert parked.status == "waiting_for_user"
    assert "will not retry automatically" in parked.result
    assert len([e for e in events.list_events(database) if e.type == "send_attempt_recorded"]) == 1
