"""Property-based tests over the task state machine.

The enumerated tests in ``test_tasks.py`` prove the paths we thought of.
These prove what enumeration cannot: that *no* sequence of operations,
including illegal and out-of-order ones, drives the store into an
impossible state.

Every operation is attempted unconditionally. A refusal is a pass — the
store is supposed to raise rather than corrupt.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from harness.config import AgentSettings
from harness.store import db, events, tasks

pytestmark = pytest.mark.slow

BUDGETS = AgentSettings().budget_snapshot()
TRACE = "trace_property"
PLAN = [{"description": "do the thing", "tools": ["web_fetch"], "completion_criteria": []}]

# Exceptions meaning "the store refused", as opposed to a crash.
REFUSALS = (
    tasks.IllegalTransition,
    tasks.TaskNotFound,
    tasks.ActionNotFound,
    tasks.VersionConflict,
    ValueError,
)

SETTINGS = settings(
    max_examples=50,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


def _pending(database, task_id: str) -> str:
    pending = tasks.get(database, task_id).pending_action_id
    if pending is None:
        raise tasks.ActionNotFound("no pending action")
    return pending


def _dispatch(database, task_id, argument):
    step = tasks.active_step(database, task_id)
    tasks.dispatch_action(
        database,
        task_id=task_id,
        step_id=step.step_id if step is not None else "step_absent",
        tool_id="web_fetch",
        arguments={"url": "https://example.test/x"},
        idempotency_key=f"idem_{len(tasks.list_actions(database, task_id))}",
        requires_confirmation=bool(argument),
        trace_id=TRACE,
    )


OPERATIONS = {
    "transition": lambda d, t, a: tasks.transition(d, t, str(a), trace_id=TRACE),
    "commit_plan": lambda d, t, a: tasks.commit_plan(d, t, PLAN, trace_id=TRACE, revision=bool(a)),
    "dispatch": _dispatch,
    "complete": lambda d, t, a: tasks.complete_action(
        d, _pending(d, t), receipt={"ok": bool(a)}, ok=bool(a), trace_id=TRACE
    ),
    "confirm": lambda d, t, _: tasks.confirm_action(d, t, _pending(d, t), trace_id=TRACE),
    "cancel": lambda d, t, _: tasks.cancel(d, t, trace_id=TRACE),
    "force_expire": lambda d, t, _: tasks.force_expire(d, t, trace_id=TRACE, result="property"),
    "strike": lambda d, t, _: tasks.record_strike(
        d, t, trace_id=TRACE, event_type="action_denied", payload={}
    ),
    "park": lambda d, t, _: tasks.park_for_reconciliation(d, _pending(d, t), trace_id=TRACE),
}

operations = st.one_of(
    st.tuples(st.just("transition"), st.sampled_from(sorted(tasks.LEGAL_TRANSITIONS))),
    *(st.tuples(st.just(name), st.booleans()) for name in ("commit_plan", "dispatch", "complete")),
    *(
        st.tuples(st.just(name), st.none())
        for name in ("confirm", "cancel", "force_expire", "strike", "park")
    ),
)


def _fresh(directory: str):
    database = db.Database(Path(directory) / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database, tasks.create(database, goal="Property", budgets=BUDGETS, trace_id=TRACE)


def _assert_invariants(database, task_id: str, previous: tasks.Task) -> tasks.Task:
    task = tasks.get(database, task_id)
    actions = {action.action_id: action for action in tasks.list_actions(database, task_id)}

    assert task.status in tasks.LEGAL_TRANSITIONS, f"undeclared status {task.status!r}"

    # A finished task has nothing left in flight. The documented exception is
    # an exit that raced a tool already in the network: the pointer survives
    # so its completion boundary can discard the result, and nothing new can
    # dispatch because the task is terminal. Both exits that can race a
    # running tool qualify — cancellation and expiry — and they share one
    # cleanup (`tasks._settle_pending_action_on_exit`). A pointer surviving
    # any *other* terminal status is a stranded action.
    if task.status in tasks.TERMINAL_STATUSES and task.pending_action_id is not None:
        assert task.status in {"cancelled", "expired"}

    if task.pending_action_id is not None:
        pending = actions[task.pending_action_id]
        assert pending.status == "pending"
        assert pending.task_id == task_id

    assert len([a for a in actions.values() if a.status == "pending"]) <= 1
    assert task.version >= previous.version
    for counter in ("steps", "tool_calls", "failures", "revisions"):
        assert task.spent[counter] >= previous.spent[counter]
    for action in actions.values():
        if action.confirmed_at is not None:
            assert action.requires_confirmation

    # Every recorded transition is a declared edge, with no exceptions. There
    # used to be one: `force_expire` reached `expired` from sources the table
    # did not list, so this loop had to wave `expired` past. Phase 4 §0.3 gave
    # every non-terminal status an `expired` exit, so the carve-out is gone and
    # the table is checked for every edge.
    for event in events.list_events(database):
        if event.type != "task_transition" or event.task_id != task_id:
            continue
        source, target = event.payload["from"], event.payload["to"]
        assert source != target, f"same-status change recorded as a transition: {source}"
        assert target in tasks.LEGAL_TRANSITIONS[source], f"undeclared edge {source} -> {target}"

    return task


@SETTINGS
@given(sequence=st.lists(operations, min_size=1, max_size=12))
def test_no_operation_sequence_reaches_an_impossible_state(sequence):
    with tempfile.TemporaryDirectory() as directory:
        database, task = _fresh(directory)
        previous = task
        for name, argument in sequence:
            try:
                OPERATIONS[name](database, task.task_id, argument)
            except REFUSALS:
                pass
            previous = _assert_invariants(database, task.task_id, previous)


@SETTINGS
@given(sequence=st.lists(operations, min_size=1, max_size=10))
def test_a_terminal_task_stays_terminal(sequence):
    with tempfile.TemporaryDirectory() as directory:
        database, task = _fresh(directory)
        tasks.transition(database, task.task_id, "cancelled", trace_id=TRACE)
        for name, argument in sequence:
            try:
                OPERATIONS[name](database, task.task_id, argument)
            except REFUSALS:
                pass
            assert tasks.get(database, task.task_id).status == "cancelled"


@SETTINGS
@given(keys=st.lists(st.sampled_from(["a", "b", "c"]), min_size=2, max_size=8))
def test_an_idempotency_key_never_produces_a_second_action(keys):
    """However often a key is replayed, it names exactly one action."""
    with tempfile.TemporaryDirectory() as directory:
        database, task = _fresh(directory)
        tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
        tasks.commit_plan(database, task.task_id, PLAN, trace_id=TRACE)
        step_id = tasks.active_step(database, task.task_id).step_id
        seen: dict[str, str] = {}

        for key in keys:
            try:
                action = tasks.dispatch_action(
                    database,
                    task_id=task.task_id,
                    step_id=step_id,
                    tool_id="web_fetch",
                    arguments={"url": f"https://example.test/{key}"},
                    idempotency_key=key,
                    trace_id=TRACE,
                )
            except REFUSALS:
                continue
            if key in seen:
                assert action.action_id == seen[key]
            seen[key] = action.action_id
            tasks.complete_action(
                database, action.action_id, receipt={"ok": 1}, ok=True, trace_id=TRACE
            )

        stored = tasks.list_actions(database, task.task_id)
        assert len({action.idempotency_key for action in stored}) == len(stored)
