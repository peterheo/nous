"""Plan production, revision, and step selection."""

from __future__ import annotations

from typing import Any

from harness.agent import plan
from harness.agent.nodes.state import IterationDeps, IterationState, node
from harness.store import tasks


@node("plan_task")
async def plan_task(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    update: dict[str, Any] = {}
    if task.status == "queued":
        task = tasks.transition(
            deps.database, state["task_id"], "planning", trace_id=state["trace_id"]
        )
        update = {"task": task, "task_version": task.version}
    if task.status == "planning":
        try:
            await plan.produce(
                deps.database,
                deps.llm,
                deps.registry,
                task_id=state["task_id"],
                context_settings=deps.context_settings,
                trace_id=state["trace_id"],
                retrieved_memories=state["retrieved_memories"],
                prior_tasks=state["prior_tasks"],
            )
        except plan.PlanRejected:
            pass
    return update | {"route": "ok"}


@node("select_step")
async def select_step(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    step = tasks.active_step(deps.database, state["task_id"])
    steps = tasks.get_steps(deps.database, task.plan_id or "")
    spent = dict(task.spent)
    spent["steps"] = int(spent.get("steps", 0)) + 1
    task = tasks.update_runtime(
        deps.database, state["task_id"], trace_id=state["trace_id"], spent=spent
    )
    return {
        "active_step": step,
        "steps": steps,
        "task": task,
        "task_version": task.version,
        "route": "ok",
    }


@node("revise_plan_gate")
async def revise_plan_gate(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    current = tasks.get(deps.database, state["task_id"])
    if int(current.spent.get("revisions", 0)) < int(current.budgets["max_plan_revisions"]):
        return {"route": "ok"}
    tasks.record_event(
        deps.database,
        state["task_id"],
        trace_id=state["trace_id"],
        event_type="budget_exhausted",
        payload={"budget": "max_plan_revisions"},
    )
    return {"route": "exhausted", "fail_reason": "plan revision budget exhausted"}


@node("revise_plan")
async def revise_plan(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    try:
        await plan.produce(
            deps.database,
            deps.llm,
            deps.registry,
            task_id=state["task_id"],
            context_settings=deps.context_settings,
            trace_id=state["trace_id"],
            revision=True,
            retrieved_memories=state["retrieved_memories"],
            prior_tasks=state["prior_tasks"],
        )
    except plan.PlanRejected:
        # `produce` has already failed the task with the rule that rejected both
        # attempts, exactly as `plan_task` relies on for a first plan. Letting it
        # out of the node instead turns a task that terminated with a recorded
        # reason into an iteration that crashed on top of it.
        pass
    return {"route": "ok"}
