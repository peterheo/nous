"""Task load, budget gating, and the terminal nodes: user hand-off, finish, fail, error."""

from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig

from harness.agent.execution import budget_failure, evaluate_criteria
from harness.agent.nodes.state import IterationDeps, IterationState, node
from harness.store import jobs, tasks


@node("load_task")
async def load_task(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = tasks.get(deps.database, state["task_id"])
    terminal = task.status in tasks.TERMINAL_STATUSES or task.status in {
        "waiting_for_user",
        "paused",
    }
    return {
        "task": task,
        "task_version": task.version,
        "route": "end" if terminal else "ok",
    }


@node("budget_guard")
async def budget_guard(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    if budget_failure(deps.database, state["task"], trace_id=state["trace_id"]):
        return {"route": "end"}
    return {"route": "pending_action" if state["task"].pending_action_id is not None else "ok"}


@node("ask_user")
async def ask_user(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    assert state["decision"] is not None
    tasks.transition(
        deps.database,
        state["task_id"],
        "waiting_for_user",
        trace_id=state["trace_id"],
        result=state["decision"]["message"],
    )
    return {"route": "ok"}


@node("refuse_finish")
async def refuse_finish(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    incomplete = [value for value in state["steps"] if value.status not in {"completed", "skipped"}]
    payload: dict[str, Any] = {
        "reason": "unfinished_steps",
        "unfinished": [
            {
                "step_id": value.step_id,
                "seq": value.seq,
                "description": value.description[:120],
            }
            for value in incomplete[:5]
        ],
    }
    if incomplete:
        first = incomplete[0]
        criteria = first.completion_criteria
        if first.status == "active" and any(
            criterion["verification"] == "asserted" for criterion in criteria
        ):
            payload["blocked_by"] = "asserted_criteria_require_complete_step"
        elif first.status == "active":
            failures, _claims = evaluate_criteria(
                deps.database,
                state["task_id"],
                first,
                deps.gateway.workspace,
                deps.gateway.registry,
            )
            if failures:
                payload["blocked_by"] = "completion_criteria_failed"
                payload["failures"] = failures
        payload["guidance"] = (
            "finish is allowed only after every plan step is completed. Return "
            f'complete_step with step_id "{first.step_id}" first; non-asserted '
            "criteria are validated against durable observations and asserted "
            "criteria are recorded as your claims. Finish only once no steps remain."
        )
    tasks.record_event(
        deps.database,
        state["task_id"],
        trace_id=state["trace_id"],
        event_type="decision_refused",
        payload=payload,
    )
    return {"route": "ok"}


@node("complete_task")
async def complete_task(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    assert state["decision"] is not None

    def enqueue_answer_distillation(connection, event) -> None:
        jobs.enqueue_in_transaction(
            connection,
            kind="distill_answer",
            payload={
                "task_id": state["task_id"],
                "source_event_id": event.event_id,
                "trace_id": state["trace_id"],
                "session_id": event.session_id,
            },
        )

    tasks.transition(
        deps.database,
        state["task_id"],
        "completed",
        trace_id=state["trace_id"],
        result=state["decision"]["result"],
        after_event=enqueue_answer_distillation,
    )
    # Phase 12 reflection would attach before/after this boundary once governed.
    return {"route": "ok"}


@node("fail_task")
async def fail_task(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    tasks.transition(
        deps.database,
        state["task_id"],
        "failed",
        trace_id=state["trace_id"],
        result=tasks.partial_result(
            deps.database, state["task_id"], state.get("fail_reason") or "agent failed"
        ),
    )
    return {"route": "ok"}


async def error(state: IterationState, config: RunnableConfig) -> dict[str, Any]:
    """Explicit graph terminal; re-raising remains the caller's responsibility."""
    del state, config
    return {"route": "end"}


async def graph_end(state: IterationState) -> dict[str, Any]:
    """Compatibility terminal for async conditional routes on Python 3.14.

    LangGraph 1.2.9 stalls until a node timeout when an async conditional edge
    targets ``END`` directly on Python 3.14. A no-op node followed by a static
    edge has identical state semantics and completes immediately.
    """
    del state
    return {"route": "end"}
