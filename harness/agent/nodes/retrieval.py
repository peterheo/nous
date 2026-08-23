"""Context assembly: prior tasks, core memory, recent observations, and semantic retrieval."""

from __future__ import annotations

import asyncio
from typing import Any

from harness.agent.memory import retrieve_for_task
from harness.agent.nodes.state import IterationDeps, IterationState, node
from harness.context.assemble import ContextItem
from harness.store import core, sessions, tasks


@node("load_context")
async def load_context(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    prior_tasks = tasks.prior_session_context(deps.database, state["task_id"])
    if task.status in {"queued", "planning"}:
        route = "plan"
    elif task.status == "running":
        route = "running"
    else:
        route = "end"
    return {
        "prior_tasks": prior_tasks,
        "route": route,
    }


def _served_core_content(deps: IterationDeps, task: tasks.Task) -> str | None:
    partition = sessions.partition_of(deps.database, task.session_id)
    value = core.served(deps.database, partition=partition)
    return value.content if value is not None else None


async def _semantic_context(
    state: IterationState,
    deps: IterationDeps,
) -> list[ContextItem]:
    if deps.memory_settings is None:
        return []
    return await retrieve_for_task(
        deps.database,
        deps.llm,
        state["task"],
        memory_settings=deps.memory_settings,
        context_settings=deps.context_settings,
        query_prefix=deps.embedding_query_prefix,
        trace_id=state["trace_id"],
        prior_tasks=state["prior_tasks"],
    )


@node("retrieve_context_parallel")
async def retrieve_context_parallel(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    """Load independent context concurrently with one model-bearing branch.

    Semantic retrieval owns the only possible embed/judge calls. Core memory
    and recent observations are read-only SQLite work dispatched to worker
    threads, so this node never creates concurrent model calls. Results are
    awaited and assigned in the fixed context-assembly order, independent of
    completion order.
    """
    route = state["route"]
    prior_memories = state.get("retrieved_memories")
    if route == "plan":
        return {
            "retrieved_memories": (
                prior_memories if prior_memories else await _semantic_context(state, deps)
            ),
            "core_memory": None,
            "recent_context": [],
            "route": route,
        }

    if prior_memories:
        core_memory, recent_context = await asyncio.gather(
            asyncio.to_thread(_served_core_content, deps, state["task"]),
            asyncio.to_thread(tasks.recent_observations, deps.database, state["task_id"]),
        )
        retrieved_memories = prior_memories
    else:
        results = await asyncio.gather(
            _semantic_context(state, deps),
            asyncio.to_thread(_served_core_content, deps, state["task"]),
            asyncio.to_thread(tasks.recent_observations, deps.database, state["task_id"]),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result
        retrieved_memories, core_memory, recent_context = results
    return {
        "retrieved_memories": retrieved_memories,
        "core_memory": core_memory,
        "recent_context": recent_context,
        "route": route,
    }


@node("load_observations")
async def load_observations(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    # Scoped across each current step's lineage, not to its literal id. A
    # revision mints fresh ids for every step it writes, so the literal test
    # emptied `observed` after *any* revision — including the criterion-only
    # repair the harness itself prescribes, whose whole promise is that the
    # receipts survive. task_075b3f2d (2026-08-01) was told its five confirmed
    # calendar writes had vanished and revised again rather than completing,
    # three times, to the budget. `equivalent_step_ids` is the same resolution
    # `evaluate_criteria` already uses, so the model now sees what its criteria
    # are actually checked against.
    current_step_ids = {
        equivalent
        for step in tasks.get_steps(deps.database, task.plan_id or "")
        for equivalent in tasks.equivalent_step_ids(deps.database, step.step_id)
    }
    observed = [
        action
        for action in tasks.list_actions(deps.database, state["task_id"])
        if action.step_id in current_step_ids and action.receipt is not None
    ]
    update: dict[str, Any] = {"observed": observed}
    if tasks.identical_observation_run(observed) >= 3:
        if int(task.spent.get("revisions", 0)) < int(task.budgets["max_plan_revisions"]):
            return update | {"route": "revise"}
        return update | {"route": "fail", "fail_reason": "repeated observation loop"}
    return update | {"route": "ok"}
