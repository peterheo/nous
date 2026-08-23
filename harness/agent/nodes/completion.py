"""Step completion: refusal, criteria evaluation, and the commit."""

from __future__ import annotations

from typing import Any

from harness.agent import validators
from harness.agent.execution import active_step_hint, evaluate_criteria
from harness.agent.nodes.state import IterationDeps, IterationState, node
from harness.store import events, tasks


@node("refuse_complete_step")
async def refuse_complete_step(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    reason = "all_steps_complete_use_finish" if state["all_steps_complete"] else "step_not_active"
    tasks.record_strike(
        deps.database,
        state["task_id"],
        trace_id=state["trace_id"],
        event_type="decision_refused",
        payload={"reason": reason} | active_step_hint(state["active_step"]),
    )
    return {"route": "ok"}


@node("evaluate_completion")
async def evaluate_completion(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    step = state["active_step"]
    assert step is not None
    criteria = state.get("criteria")
    if criteria is None:
        criteria = evaluate_criteria(
            deps.database, state["task_id"], step, deps.gateway.workspace, deps.gateway.registry
        )
    return {"criteria": criteria, "route": "failures" if criteria[0] else "ok"}


@node("refuse_completion")
async def refuse_completion(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    step = state["active_step"]
    criteria = state["criteria"]
    assert step is not None and criteria is not None
    payload = {
        "reason": "completion_criteria_failed",
        "failures": criteria[0],
        "step_id": step.step_id,
    }
    previous = events.latest_for_task(deps.database, state["task_id"], "decision_refused")
    tasks.record_event(
        deps.database,
        state["task_id"],
        trace_id=state["trace_id"],
        event_type="decision_refused",
        payload=payload,
    )
    if previous is None or previous.payload != payload:
        return {"route": "ok"}
    tasks.record_event(
        deps.database,
        state["task_id"],
        trace_id=state["trace_id"],
        event_type="loop_detected",
        payload={"reason": "repeated_completion_refusal", "step_id": step.step_id},
    )
    if not validators.has_step_observation(
        deps.database, task_id=state["task_id"], step_id=step.step_id
    ):
        # Revising is the wrong remedy here and actively feeds the loop: a
        # revision writes fresh step ids, so the replacement step is unobserved
        # for exactly the same reason and the next refusal is identical. The
        # repair is to call the tool, which the refusal detail now says. Strike
        # rather than revise so ignoring that is bounded by
        # `max_consecutive_failures` instead of burning a plan revision.
        #
        # Recorded under its own event type on purpose: a second
        # `decision_refused` row would become the `previous` payload compared
        # above and would stop the next repeat being detected at all.
        tasks.record_strike(
            deps.database,
            state["task_id"],
            trace_id=state["trace_id"],
            event_type="completion_without_tool_call",
            payload={"step_id": step.step_id, "tools": list(step.tools)},
        )
        return {"route": "ok"}
    current = tasks.get(deps.database, state["task_id"])
    if int(current.spent.get("revisions", 0)) < int(current.budgets["max_plan_revisions"]):
        return {"route": "revise"}
    return {"route": "fail", "fail_reason": "repeated completion refusal"}


@node("commit_step_completion")
async def commit_step_completion(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    step = state["active_step"]
    criteria = state["criteria"]
    assert step is not None and criteria is not None
    tasks.complete_step(
        deps.database,
        state["task_id"],
        step.step_id,
        trace_id=state["trace_id"],
        claimed_criteria=criteria[1],
    )
    # Phase 12 reflection would attach after this durable boundary.
    return {"route": "ok"}
