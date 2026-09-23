"""Plan revision and the snapshot read a running task offers the model.

Covers a revision's effect on the active step and completed work, the partial
result a task that stops early reports, and how long resolved planning
feedback survives in the observation window `recent_observations` returns.
Fixtures and the `confirmed` helper live in ``conftest.py``, shared with
``test_task_rows.py`` and ``test_actions.py``.
"""

from __future__ import annotations

import json

import pytest

from harness.store import tasks
from tests.store.conftest import DISCLOSURE, confirmed, dispatch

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


def test_an_auto_accepted_external_effect_that_landed_is_reported(
    database, running, trace_id, step_id
):
    """`task_c8354b1a` (2026-09-23) created Vikunja reminder 31 through an
    auto-accepted external call and reported ``performed_effects []`` —
    the confirmed-only filter predates the 2026-08-27 auto-accept direction
    (`agent/nodes/dispatch.py`), under which most external calls dispatch
    with `requires_confirmation` 0 and carry an `external_calls` row instead.
    """
    action = dispatch(
        database, running.task_id, trace_id, step_id, external_disclosure=dict(DISCLOSURE)
    )
    tasks.complete_action(
        database, action.action_id, receipt={"ok": True}, ok=True, trace_id=trace_id
    )

    result = json.loads(tasks.partial_result(database, running.task_id, "budget exhausted"))

    assert result["performed_effects"] == [{"action_id": action.action_id, "tool_id": "web_fetch"}]


def test_a_confirmed_local_file_mutation_is_reported(database, running, trace_id, step_id):
    action = dispatch(
        database,
        running.task_id,
        trace_id,
        step_id,
        tool_id="write_file",
        arguments={"path": "notes.txt", "content": "hi"},
        idempotency_key="idem_write",
        requires_confirmation=True,
    )
    tasks.confirm_action(database, running.task_id, action.action_id, trace_id=trace_id)
    tasks.complete_action(
        database, action.action_id, receipt={"ok": True}, ok=True, trace_id=trace_id
    )

    result = json.loads(tasks.partial_result(database, running.task_id, "budget exhausted"))

    assert result["performed_effects"] == [{"action_id": action.action_id, "tool_id": "write_file"}]


def test_a_completed_local_non_external_action_is_not_reported(
    database, running, trace_id, step_id
):
    action = dispatch(
        database,
        running.task_id,
        trace_id,
        step_id,
        tool_id="next_occurrence",
        arguments={"cron": "0 9 * * *"},
        idempotency_key="idem_local",
    )
    tasks.complete_action(
        database, action.action_id, receipt={"ok": True}, ok=True, trace_id=trace_id
    )

    result = json.loads(tasks.partial_result(database, running.task_id, "budget exhausted"))

    assert result["performed_effects"] == []


def test_a_failed_external_action_is_not_reported(database, running, trace_id, step_id):
    action = dispatch(
        database, running.task_id, trace_id, step_id, external_disclosure=dict(DISCLOSURE)
    )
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
