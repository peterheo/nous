"""A completion criterion resolves `latest` against every member of the batch
that just ran, and a failed retry never inherits an earlier success.

A completion criterion is the gate between "the tool ran" and "the step is
done", so what `latest` resolves to decides whether a step can ever complete.
`task_9c6e0837` (2026-08-08) could not: a parallel batch put three receipts
with different envelopes on one step, `observation_field_true(latest, …)` saw
only the newest, and the field the criteria named lived on the first member.
Every retry failed identically until `max_steps`.

Real database, because the receipts are durable rows and the lineage scoping
is a real query.
"""

from __future__ import annotations

from harness.agent import validators
from harness.config import AgentSettings
from harness.store import tasks

TRACE = "trace_validators"
BUDGETS = AgentSettings().budget_snapshot()


def _step(database):
    task = tasks.create(database, goal="Read menus", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Fetch menus", "tools": ["web_fetch"], "completion_criteria": []}],
        trace_id=TRACE,
    )
    return task, tasks.active_step(database, task.task_id).step_id


def _settle(database, action, receipt, *, ok=True):
    tasks.complete_action(database, action.action_id, receipt=receipt, ok=ok, trace_id=TRACE)


def test_a_criterion_sees_every_member_of_the_batch_that_just_ran(database):
    """The batch is one dispatch, so its members are one observation. Only
    the first member carries `results` here — exactly the shape that killed
    `task_9c6e0837`, where a search led two fetches and the criteria named a
    field that only the search receipt had."""
    task, step_id = _step(database)
    actions = tasks.dispatch_action_batch(
        database,
        task_id=task.task_id,
        step_id=step_id,
        calls=[
            {
                "tool_id": "web_fetch",
                "arguments": {"url": f"https://example.test/{index}"},
                "idempotency_key": f"idem_{index}",
                "external_disclosure": None,
            }
            for index in range(3)
        ],
        trace_id=TRACE,
    )
    tasks.complete_action_batch(
        database,
        actions[0].batch_id,
        results={
            actions[0].action_id: {"receipt": {"ok": True, "results": True}, "ok": True},
            actions[1].action_id: {"receipt": {"ok": True, "contents": "a"}, "ok": True},
            actions[2].action_id: {"receipt": {"ok": True, "contents": "b"}, "ok": True},
        },
        trace_id=TRACE,
    )

    result = validators.evaluate(
        database,
        task_id=task.task_id,
        workspace="/tmp",
        validator="observation_field_true(latest, results)",
        step_id=step_id,
    )

    assert result.passed, "a field on any member of the newest batch is observable"


def test_a_failed_retry_cannot_pass_on_an_earlier_success(database):
    """The reason this stayed scoped to one dispatch. Searching the whole
    step would let a criterion assert success from a receipt that a later
    attempt already contradicted."""
    task, step_id = _step(database)
    first = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step_id,
        tool_id="web_fetch",
        arguments={"url": "https://example.test/a"},
        idempotency_key="idem_first",
        trace_id=TRACE,
    )
    _settle(database, first, {"ok": True})
    second = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step_id,
        tool_id="web_fetch",
        arguments={"url": "https://example.test/b"},
        idempotency_key="idem_second",
        trace_id=TRACE,
    )
    _settle(database, second, {"ok": False}, ok=False)

    result = validators.evaluate(
        database,
        task_id=task.task_id,
        workspace="/tmp",
        validator="observation_field_true(latest, ok)",
        step_id=step_id,
    )

    assert not result.passed, "the newest dispatch is what a deterministic gate judges"
