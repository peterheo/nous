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


@pytest.mark.parametrize("size", [1, 2, 4])
def test_one_dispatch_contract_covers_a_single_call_and_a_batch(
    database, running, trace_id, step_id, size
):
    """A single action is a batch of one, dispatched by the same contract.

    Two dispatch paths were maintained side by side until 2026-08-07: one for
    a lone action and one for a two-to-four call read batch, each with its own
    replay check, spend arithmetic, and event sequence. They are one path now,
    so the guarantee is stated once over the call count as data.
    """
    calls = [
        {
            "tool_id": "read_file",
            "arguments": {"path": f"note_{index}.txt"},
            "idempotency_key": f"idem_{index}",
            "external_disclosure": None,
        }
        for index in range(size)
    ]

    actions = tasks.dispatch_action_batch(
        database, task_id=running.task_id, step_id=step_id, calls=calls, trace_id=trace_id
    )

    task = tasks.get(database, running.task_id)
    assert len(actions) == size
    assert task.status == "waiting_for_tool"
    assert task.pending_action_id == actions[0].action_id
    assert task.spent["tool_calls"] == size
    assert [action.status for action in actions] == ["pending"] * size
    dispatched = [
        event for event in events.list_events(database) if event.type == "action_dispatched"
    ]
    assert len(dispatched) == size, "every member owes its own dispatch event"


def test_a_batch_of_one_keeps_the_confirmation_capability(database, running, trace_id, step_id):
    """Generalizing must not cost the single path what only it could do.

    The old batch contract refused confirmation outright, so folding the
    single path into it would have silently dropped operator gating. The
    restriction belongs to batches of more than one, not to the shape.
    """
    actions = tasks.dispatch_action_batch(
        database,
        task_id=running.task_id,
        step_id=step_id,
        calls=[
            {
                "tool_id": "web_fetch",
                "arguments": {"url": "https://example.test/a"},
                "idempotency_key": "idem_confirm",
                "external_disclosure": None,
                "requires_confirmation": True,
            }
        ],
        trace_id=trace_id,
    )

    task = tasks.get(database, running.task_id)
    assert task.status == "waiting_for_user"
    assert actions[0].requires_confirmation is True
    assert actions[0].confirmed_at is None

    with pytest.raises(ValueError, match="cannot require confirmation"):
        tasks.dispatch_action_batch(
            database,
            task_id=running.task_id,
            step_id=step_id,
            calls=[
                {
                    "tool_id": "web_fetch",
                    "arguments": {"url": "https://example.test/b"},
                    "idempotency_key": "idem_b",
                    "external_disclosure": None,
                    "requires_confirmation": True,
                },
                {
                    "tool_id": "web_fetch",
                    "arguments": {"url": "https://example.test/c"},
                    "idempotency_key": "idem_c",
                    "external_disclosure": None,
                    "requires_confirmation": True,
                },
            ],
            trace_id=trace_id,
        )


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


def test_dispatching_against_an_unknown_step_is_refused_by_the_store(database, running, trace_id):
    """`create` validates both of its foreign keys and raises a domain error;
    `dispatch_action` validated neither and let SQLite refuse `step_id` with a
    raw `IntegrityError`. Found by `test_task_properties.py`, unreachable from
    the one production caller (which always passes a real step), and repaired
    where the other two are — in the store, so no caller can opt out."""
    with pytest.raises(ValueError, match="unknown step"):
        tasks.dispatch_action(
            database,
            task_id=running.task_id,
            step_id="step_absent",
            tool_id="web_fetch",
            arguments={"url": "https://example.test/x"},
            idempotency_key="idem_absent_step",
            trace_id=trace_id,
        )

    assert tasks.get(database, running.task_id).pending_action_id is None
    assert tasks.list_actions(database, running.task_id) == []


def test_expiring_settles_a_waiting_action_but_lets_a_running_tool_finish(
    database, running, trace_id, step_id
):
    """`force_expire` owes the same pending-action cleanup as `cancel`.

    Found by `test_task_properties.py` as `expired` retaining a pointer.
    Expiry races an in-flight tool exactly the way cancellation does, so the
    running-tool half is deliberate — but an action parked on confirmation
    never started, and leaving it `pending` under a terminal task strands it:
    nothing dispatches from a terminal task, and no completion boundary is
    coming to settle it.
    """
    waiting = dispatch(database, running.task_id, trace_id, step_id, requires_confirmation=True)
    tasks.force_expire(database, running.task_id, trace_id=trace_id, result="deadline")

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
        idempotency_key="idem_other_expire",
    )
    tasks.force_expire(database, other.task_id, trace_id=trace_id, result="deadline")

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
    assert "confirmation_requested" in {event.type for event in events.list_events(database)}, (
        "parking must leave the durable record the operator is answering"
    )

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


# --------------------------------------------------------------------------
# Confirmation reuse across a retry
# --------------------------------------------------------------------------


def confirmed(database, task_id, trace_id, step_id, **kwargs):
    """Dispatch a confirmation-gated action and grant the confirmation."""
    action = dispatch(
        database,
        task_id,
        trace_id,
        step_id,
        requires_confirmation=True,
        external_disclosure=dict(DISCLOSURE),
        **kwargs,
    )
    tasks.confirm_action(database, task_id, action.action_id, trace_id=trace_id)
    return action


def test_a_confirmed_action_that_failed_lends_its_confirmation_to_an_identical_retry(
    database, running, trace_id, step_id
):
    """Approval names an intent; a tool that failed spent none of it.

    `task_5c3dc0b5` (2026-07-29) asked the operator to approve the same
    `mcp.firecrawl.scrape` twice within thirteen seconds — byte-identical
    arguments, same step — because the retry minted a fresh action row and the
    gateway admits an action only with its own `confirmed_at`. Re-asking for an
    attempt that demonstrably left no effect is a defect, not a safeguard.
    """
    first = confirmed(database, running.task_id, trace_id, step_id)
    tasks.complete_action(
        database, first.action_id, receipt={"ok": False}, ok=False, trace_id=trace_id
    )

    retry = dispatch(
        database,
        running.task_id,
        trace_id,
        step_id,
        requires_confirmation=True,
        external_disclosure=dict(DISCLOSURE),
        idempotency_key="idem_two",
    )

    assert retry.arguments_hash == first.arguments_hash
    assert retry.confirmed_at is not None, "the operator was asked to approve this twice"
    assert tasks.get(database, running.task_id).status == "waiting_for_tool", "parked again"
    reused = [e for e in events.list_events(database) if e.type == "confirmation_reused"]
    assert [e.payload["inherited_from"] for e in reused] == [first.action_id]


@pytest.mark.parametrize(
    ("ok", "overrides"),
    [
        # The approved effect landed: a second one is a second effect.
        (True, {}),
        # A different call is a different intent, however narrow the change.
        (False, {"arguments": {"url": "https://example.test/b"}}),
    ],
)
def test_confirmation_is_never_inherited_by_an_effect_or_a_different_call(
    database, running, trace_id, step_id, ok, overrides
):
    first = confirmed(database, running.task_id, trace_id, step_id)
    tasks.complete_action(database, first.action_id, receipt={"ok": ok}, ok=ok, trace_id=trace_id)

    retry = dispatch(
        database,
        running.task_id,
        trace_id,
        step_id,
        requires_confirmation=True,
        external_disclosure=dict(DISCLOSURE),
        idempotency_key="idem_two",
        **overrides,
    )

    assert retry.confirmed_at is None
    assert tasks.get(database, running.task_id).status == "waiting_for_user"
    assert not [e for e in events.list_events(database) if e.type == "confirmation_reused"]


# --------------------------------------------------------------------------
# Revision
# --------------------------------------------------------------------------


TWO_STEPS = [
    {"description": "Fetch the page", "tools": ["web_fetch"], "completion_criteria": []},
    {"description": "Write the summary", "tools": ["write_file"], "completion_criteria": []},
]


def test_a_revision_keeps_finished_work_and_does_not_rewind_the_active_step(
    database, task, trace_id
):
    """A revision repairs what is left to do, not what is already done.

    `commit_plan` marked seq 1 active unconditionally, so every revision sent
    the task back to its first step even when that step's work was complete and
    carried over by lineage. In `task_5c3dc0b5` (2026-07-29) that cost two
    `step_not_active` refusals and two redundant re-fetches of a forecast
    already in hand.
    """
    tasks.transition(database, task.task_id, "planning", trace_id=trace_id)
    tasks.commit_plan(database, task.task_id, TWO_STEPS, trace_id=trace_id)
    first = tasks.active_step(database, task.task_id)
    tasks.complete_step(database, task.task_id, first.step_id, trace_id=trace_id)

    revised = [TWO_STEPS[0], {**TWO_STEPS[1], "completion_criteria": [{"text": "repaired"}]}]
    tasks.commit_plan(database, task.task_id, revised, trace_id=trace_id, revision=True)

    active = tasks.active_step(database, task.task_id)
    steps = tasks.get_steps(database, tasks.get(database, task.task_id).plan_id)
    assert active.seq == 2, "the revision rewound to work that was already done"
    assert [step.status for step in steps] == ["completed", "active"]


def test_a_revision_that_changes_the_finished_step_starts_it_genuinely_clean(
    database, task, trace_id
):
    """Carrying completion over is lineage, not amnesty: edit the work and it
    is new work, exactly as `equivalent_step_ids` already defines identity."""
    tasks.transition(database, task.task_id, "planning", trace_id=trace_id)
    tasks.commit_plan(database, task.task_id, TWO_STEPS, trace_id=trace_id)
    first = tasks.active_step(database, task.task_id)
    tasks.complete_step(database, task.task_id, first.step_id, trace_id=trace_id)

    revised = [{**TWO_STEPS[0], "description": "Fetch the other page"}, TWO_STEPS[1]]
    tasks.commit_plan(database, task.task_id, revised, trace_id=trace_id, revision=True)

    assert tasks.active_step(database, task.task_id).seq == 1


# --------------------------------------------------------------------------
# Reporting a task that stopped early
# --------------------------------------------------------------------------


def test_a_task_that_stops_early_reports_the_effects_that_actually_landed(
    database, running, trace_id, step_id
):
    """The one thing a failure report must never omit.

    `task_5c3dc0b5` (2026-07-29) created a real calendar event, then exhausted
    `max_steps` proving it and told the operator only "budget exhausted" — the
    same false-report failure as the `task_9271cd17` incident the day before.
    An approved effect that happened is reported whatever else went wrong.
    """
    action = confirmed(database, running.task_id, trace_id, step_id)
    tasks.complete_action(
        database, action.action_id, receipt={"ok": True}, ok=True, trace_id=trace_id
    )

    result = json.loads(tasks.partial_result(database, running.task_id, "budget exhausted"))

    assert result["performed_effects"] == [{"action_id": action.action_id, "tool_id": "web_fetch"}]


def test_an_approved_effect_that_did_not_land_is_not_reported_as_one(
    database, running, trace_id, step_id
):
    action = confirmed(database, running.task_id, trace_id, step_id)
    tasks.complete_action(
        database, action.action_id, receipt={"ok": False}, ok=False, trace_id=trace_id
    )

    result = json.loads(tasks.partial_result(database, running.task_id, "budget exhausted"))

    assert result["performed_effects"] == []


# --------------------------------------------------------------------------
# The model-context lifetime of resolved planning feedback
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event_type", "payload", "survives"),
    [
        # Plan-scoped: the rejection names a plan that no longer exists.
        ("plan_rejected", {"rule_id": "P2_EVIDENCE_REQUIRED"}, False),
        # Plan-scoped: `allowed_tools` is the *step's* tool list at denial
        # time, and a revision replaces the steps it was measured against.
        (
            "action_denied",
            {
                "reason": "tool_not_allowed",
                "tool_id": "mcp.gmail.get_message",
                "allowed_tools": ["mcp.gmail.list_messages"],
            },
            False,
        ),
        # Not plan-scoped: an egress fact no revision can change.
        ("action_denied", {"reason": "host_not_allowed", "tool_id": "web_fetch"}, True),
        # Not plan-scoped: the model emitted output no plan boundary repairs.
        ("invalid_decision_output", {"reason": "decision_schema_mismatch"}, True),
    ],
)
def test_planning_feedback_a_revision_resolved_leaves_model_context(
    database, running, trace_id, event_type, payload, survives
):
    """Resolved feedback must not outlive the plan boundary that resolved it.

    `task_9f3fba1f` revised an already-corrected plan three times because the
    repaired `plan_rejected` stayed in context. `task_1a86314f` (2026-08-06)
    is the same defect one event type over: a step-scoped `tool_not_allowed`
    for `mcp.gmail.get_message` survived two revisions and was still asserting
    "allowed_tools: [list_messages]" when the active step's only tool *was*
    `get_message`. The model revised `get_message` back out, leaving only the
    completed listing step, and `P5_REVISION_PROGRESS` killed the task.

    A denial that no revision can repair has to keep replaying, or the model
    relearns it by spending the strike again.
    """
    tasks.record_event(
        database, running.task_id, trace_id=trace_id, event_type=event_type, payload=payload
    )
    tasks.commit_plan(
        database,
        running.task_id,
        [{"description": "Read the message", "tools": ["web_fetch"], "completion_criteria": []}],
        trace_id=trace_id,
        revision=True,
    )

    observed = tasks.recent_observations(database, running.task_id)

    assert [value["payload"] for value in observed if value["kind"] == "event"] == (
        [payload] if survives else []
    )


def test_a_task_of_realistic_length_appends_observations_without_shifting(
    database, running, trace_id, step_id
):
    """The observation window is the cache prefix, so it must grow by appending.

    `recent_observations` returns `sorted(...)[-limit:]` over actions *and*
    events merged, so once a task exceeds `limit` every new event pushes the
    oldest receipt out and the block's first message changes. That is exactly
    where the assembled prompt's stable prefix ends, so llama.cpp rewinds to
    before it and re-reads everything: measured live on 2026-08-08,
    `task_bd7c6f2a` re-prefilled 15,759 tokens in 13.27s on a call whose only
    new content was ~1,200 tokens, twice, having restored at 2,786.

    The limit was 12, and events count against it — a loop the agent is already
    recording as `loop_detected` evicts the very receipts the criteria need.
    Sized here to the shape live tasks actually reach: p90 is 7 actions, and
    the slow ones add several events on top.
    """
    for index in range(15):
        action = dispatch(
            database,
            running.task_id,
            trace_id,
            step_id,
            idempotency_key=f"idem_window_{index}",
            arguments={"url": f"https://example.test/{index}"},
        )
        tasks.complete_action(
            database, action.action_id, receipt={"ok": True, "n": index}, ok=True, trace_id=trace_id
        )
        tasks.record_event(
            database,
            running.task_id,
            trace_id=trace_id,
            event_type="loop_detected",
            payload={"reason": "identical_observation", "repeat": index},
        )

    window = tasks.recent_observations(database, running.task_id)
    receipts = [v["receipt"]["n"] for v in window if v["kind"] == "action"]

    assert receipts == list(range(15)), (
        "every receipt this task earned must still be offered, in order; "
        "recorded events must not evict them"
    )


def test_a_parallel_batch_counts_as_one_dispatch(database, running, trace_id, step_id):
    """The repetition limit counts decisions, and a batch is one decision.

    Counting actions instead would make a legitimate fan-out — six pages
    fetched in two batches — indistinguishable from a model re-deciding to
    search six times, which is the only thing the limit is meant to stop.
    """
    batch = tasks.dispatch_action_batch(
        database,
        task_id=running.task_id,
        step_id=step_id,
        trace_id=trace_id,
        calls=[
            {
                "tool_id": "web_fetch",
                "arguments": {"url": f"https://example.test/{n}"},
                "idempotency_key": f"idem_batch_{n}",
                "external_disclosure": None,
            }
            for n in range(3)
        ],
    )
    assert len(batch) == 3, "the fixture must actually dispatch three actions"

    assert tasks.step_tool_dispatches(database, running.task_id, step_id) == {"web_fetch": 1}


# --------------------------------------------------------------------------
# One dispatch contract
# --------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1, 3])
def test_a_dispatch_settles_the_same_way_whatever_its_width(
    database, running, trace_id, step_id, width
):
    """One action and a parallel batch are the same contract at two widths.

    They were two implementations until 2026-08-07: `dispatch_action` beside
    `dispatch_action_batch`, `complete_action` beside `complete_action_batch`,
    each pair re-deriving the same spent-counter arithmetic, pending-action
    pointer, and audit events. A second implementation of a §5.1 contract is a
    second place for it to drift, so this asserts the settled shape at both
    widths rather than either function's mechanics.
    """
    if width == 1:
        actions = [dispatch(database, running.task_id, trace_id, step_id)]
    else:
        actions = tasks.dispatch_action_batch(
            database,
            task_id=running.task_id,
            step_id=step_id,
            calls=[
                {
                    "tool_id": "web_fetch",
                    "arguments": {"url": f"https://example.test/{index}"},
                    "idempotency_key": f"idem_{index}",
                    "external_disclosure": None,
                }
                for index in range(width)
            ],
            trace_id=trace_id,
        )

    assert len(actions) == width
    dispatched = tasks.get(database, running.task_id)
    assert dispatched.status == "waiting_for_tool"
    assert dispatched.pending_action_id == actions[0].action_id
    assert dispatched.spent["tool_calls"] == width, "every call in flight is spent once"

    if width == 1:
        tasks.complete_action(
            database,
            actions[0].action_id,
            receipt={"ok": True, "seq": 0},
            ok=True,
            trace_id=trace_id,
        )
    else:
        tasks.complete_action_batch(
            database,
            actions[0].batch_id,
            results={
                action.action_id: {"receipt": {"ok": True, "seq": index}, "ok": True}
                for index, action in enumerate(actions)
            },
            trace_id=trace_id,
        )

    settled = tasks.get(database, running.task_id)
    assert settled.status == "running"
    assert settled.pending_action_id is None
    assert settled.spent["consecutive_failures"] == 0
    stored = tasks.list_actions(database, running.task_id)
    assert [value.status for value in stored] == ["completed"] * width
    assert [value.receipt["seq"] for value in stored] == list(range(width)), "declared order"
    completed_events = [
        event.payload["action_id"]
        for event in events.list_events(database)
        if event.type == "action_completed"
    ]
    assert completed_events == [value.action_id for value in actions]


def test_a_batch_wider_than_one_cannot_carry_confirmation_authority(
    database, running, trace_id, step_id
):
    """Confirmation binds one operator answer to one set of arguments. A batch
    dispatches every member before any executes, so there is no point at which
    an operator could have answered for a member — the authority narrows to a
    width-one dispatch rather than being reinterpreted for a group."""
    with pytest.raises(ValueError, match="confirmation"):
        tasks.dispatch_action_batch(
            database,
            task_id=running.task_id,
            step_id=step_id,
            calls=[
                {
                    "tool_id": "web_fetch",
                    "arguments": {"url": "https://example.test/a"},
                    "idempotency_key": "idem_a",
                    "external_disclosure": dict(DISCLOSURE, opt_in_source="confirmation"),
                },
                {
                    "tool_id": "web_fetch",
                    "arguments": {"url": "https://example.test/b"},
                    "idempotency_key": "idem_b",
                    "external_disclosure": None,
                },
            ],
            trace_id=trace_id,
        )
    assert tasks.list_actions(database, running.task_id) == [], "a refused batch writes no rows"


def test_a_task_that_cannot_replan_parks_instead_of_dying(database, trace_id):
    """A stuck task keeps its receipts and asks (DECISIONS.md 2026-08-09).

    Failing threw away work already done and told the operator nothing they
    could act on: a weather task died on `P5_REVISION_CHANGES_NOTHING` having
    twice fetched the forecast it needed. The park is resumable through the
    reply path that already exists.
    """
    task = tasks.create(
        database,
        goal="what is the weather tomorrow",
        budgets=AgentSettings().budget_snapshot(),
        trace_id=trace_id,
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id=trace_id)
    tasks.transition(database, task.task_id, "running", trace_id=trace_id)

    parked = tasks.park_for_guidance(
        database, task.task_id, question="I could not change the plan.", trace_id=trace_id
    )

    assert parked.status == "waiting_for_user"
    assert parked.result == "I could not change the plan."
    assert "guidance_requested" in [e.type for e in events.list_events(database)]

    # Resumable: the reply path already owns waiting_for_user -> running.
    resumed = tasks.reply(database, task.task_id, "try a different source", trace_id=trace_id)
    assert resumed.status == "running"


def test_every_non_terminal_status_declares_an_expired_exit():
    """§6.1 expires any non-terminal task, so the table must say so.

    It did not until Phase 4 §0.3: `queued` and `planning` had no `expired`
    edge, and `force_expire` reached it anyway through SQL that never consulted
    the table. A queued task past its deadline is not hypothetical — startup
    reconciliation walks every non-terminal task with no status filter.
    """
    for status, exits in tasks.LEGAL_TRANSITIONS.items():
        if status in tasks.TERMINAL_STATUSES:
            continue
        assert "expired" in exits, f"{status} has no expired exit"


def test_force_expire_from_queued_is_a_declared_edge(database, task, trace_id):
    assert task.status == "queued"

    expired = tasks.force_expire(
        database, task.task_id, trace_id=trace_id, result="deadline exceeded"
    )

    assert expired.status == "expired"
    transitions = [
        event.payload
        for event in events.list_events(database)
        if event.type == "task_transition"
    ]
    assert {"from": "queued", "to": "expired"} in transitions
    assert "expired" in tasks.LEGAL_TRANSITIONS["queued"]


def test_the_states_a_pending_action_can_be_parked_or_routed_from_are_declared():
    """The two §6.6 exits, as edges rather than as exemptions.

    `waiting_for_tool -> waiting_for_user` is ambiguity routing, which startup
    reconciliation performs whenever it finds a pending fire-and-forget action.
    `running -> waiting_for_external_condition` is the reconciliation park, and
    `running` is the source because a confirmed action leaves the task running
    with its action still pending — the path every verifiable external tool
    takes, since only always-confirmed tools are verified at all.
    """
    assert "waiting_for_user" in tasks.LEGAL_TRANSITIONS["waiting_for_tool"]
    for source in ("running", "waiting_for_tool"):
        assert "waiting_for_external_condition" in tasks.LEGAL_TRANSITIONS[source]
