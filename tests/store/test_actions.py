"""The action-dispatch contract: dispatch, settlement, confirmation, and
idempotency.

Invariants 5–6 from ``tests/store/CLAUDE.md``: at most one action in flight
per task, its pointer set and cleared in the same transaction as the status
it implies; and an idempotency key that names one action forever. Fixtures
and the ``dispatch``/``confirmed`` helpers live in ``conftest.py``, shared
with ``test_task_rows.py`` and ``test_task_lifecycle.py``.
"""

from __future__ import annotations

import json

import pytest

from harness.config import AgentSettings
from harness.store import events, tasks
from tests.store.conftest import BUDGETS, DISCLOSURE, confirmed, dispatch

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

    confirmed_action = tasks.confirm_action(
        database, running.task_id, action.action_id, trace_id=trace_id
    )
    assert confirmed_action.confirmed_at is not None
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
