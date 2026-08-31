"""Parallel-safe batch admission, fan-out execution, and settlement."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphBubbleUp
from langgraph.types import Send

from harness.agent.execution import fingerprint_count, ingest_completed_action, write_preconditions
from harness.agent.nodes.state import IterationDeps, IterationState, deps_of, node
from harness.store import tasks
from harness.temporal import relative_calendar_year_error
from harness.tools.registry import ArgumentsInvalidError, ToolSpec


class _ParallelAdmissionError(ValueError):
    def __init__(
        self,
        tool_id: str,
        reason: str,
        *,
        revisable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(reason)
        self.denial = {
            "tool_id": tool_id,
            "reason": reason,
            "revisable": revisable,
            "details": details or {},
        }


def _prepare_parallel_spec(
    state: IterationState,
    deps: IterationDeps,
    call: dict[str, Any],
) -> tuple[ToolSpec, dict[str, Any]]:
    task = state["task"]
    step = state["active_step"]
    assert step is not None
    tool_id = call["tool_id"]
    if tool_id not in step.tools:
        raise _ParallelAdmissionError(
            tool_id,
            "tool_not_allowed",
            revisable=True,
            details={"allowed_tools": sorted(step.tools)},
        )
    try:
        spec, arguments = deps.gateway.prepare(
            tool_id, call["arguments"], allowed_tools=set(step.tools)
        )
    except ArgumentsInvalidError as error:
        raise _ParallelAdmissionError(tool_id, str(error), revisable=True) from error
    if not spec.parallel_safe:
        raise _ParallelAdmissionError(tool_id, "tool_not_parallel_safe")
    if spec.mcp_tool_name in {"create_event", "list_events", "update_event"}:
        temporal_error = relative_calendar_year_error(
            arguments,
            goals=[
                *(str(value.get("goal", "")) for value in state["prior_tasks"][-2:]),
                task.goal,
            ],
        )
        if temporal_error is not None:
            raise _ParallelAdmissionError(tool_id, temporal_error)
    if spec.side_effect_level != "none" and not write_preconditions(deps.database, task, step):
        raise _ParallelAdmissionError(tool_id, "gating_criterion_unmet")
    return spec, arguments


def _parallel_repeat_guard(
    state: IterationState,
    deps: IterationDeps,
    spec: ToolSpec,
    arguments: dict[str, Any],
    fingerprints: set[tuple[str, str]],
) -> dict[str, Any] | None:
    task = state["task"]
    arg_hash = tasks.arguments_hash(arguments)
    fingerprint = (spec.tool_id, arg_hash)
    if fingerprint in fingerprints:
        raise _ParallelAdmissionError(spec.tool_id, "duplicate_parallel_call")
    fingerprints.add(fingerprint)
    repeats = fingerprint_count(
        deps.database,
        task.task_id,
        spec.tool_id,
        arg_hash,
        ignored_arguments=spec.generated_id_params,
    )
    if repeats >= 2:
        tasks.record_event(
            deps.database,
            task.task_id,
            trace_id=state["trace_id"],
            event_type="loop_detected",
            payload={
                "arguments_hash": arg_hash,
                "repeat": repeats + 1,
                "tool_id": spec.tool_id,
            },
        )
    if repeats < 3:
        return None
    if int(task.spent.get("revisions", 0)) < int(task.budgets["max_plan_revisions"]):
        return {"route": "revise"}
    return {"route": "fail", "fail_reason": "repeated action loop"}


def _parallel_external_disclosure(
    spec: ToolSpec, arguments: dict[str, Any]
) -> dict[str, object] | None:
    if spec.side_effect_level != "external":
        return None
    host = spec.hosts[0]
    if spec.tool_id == "web_fetch":
        host = urlsplit(arguments["url"]).hostname or ""
        if host not in spec.hosts:
            raise _ParallelAdmissionError(spec.tool_id, "host_not_allowed", revisable=True)
    return spec.disclosure(host=host, opt_in_source="config:egress.enabled")


@node("parallel_tool_admission")
async def parallel_tool_admission(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    """Admit a bounded all-or-nothing batch of explicitly safe reads."""
    task = state["task"]
    step = state["active_step"]
    decision = state["decision"]
    assert step is not None and decision is not None
    raw_calls = decision["calls"]
    first_tool_id = raw_calls[0]["tool_id"]
    remaining = int(task.budgets["max_tool_calls"]) - int(task.spent.get("tool_calls", 0))
    if len(raw_calls) > remaining:
        return {
            "denial": {
                "tool_id": first_tool_id,
                "reason": "insufficient_parallel_tool_budget",
                "revisable": False,
            },
            "route": "deny",
        }

    current_plan = tasks.get_plan(deps.database, task.plan_id or "")
    if current_plan is None:
        raise ValueError("task has no committed plan")
    attempt = tasks.action_attempt(deps.database, task.task_id, step.step_id)
    prepared: list[dict[str, Any]] = []
    fingerprints: set[tuple[str, str]] = set()
    for index, call in enumerate(raw_calls):
        try:
            spec, arguments = _prepare_parallel_spec(state, deps, call)
            repeat_route = _parallel_repeat_guard(state, deps, spec, arguments, fingerprints)
            if repeat_route is not None:
                return repeat_route
            external_disclosure = _parallel_external_disclosure(spec, arguments)
        except _ParallelAdmissionError as error:
            return {"denial": error.denial, "route": "deny"}
        key = f"{task.task_id}:{current_plan.version}:{step.seq}:{attempt}:parallel:{index}"
        try:
            arguments = deps.registry.bind_idempotency_arguments(spec.tool_id, arguments, key)
        except ArgumentsInvalidError as error:
            return {
                "denial": {
                    "tool_id": spec.tool_id,
                    "reason": str(error),
                    "revisable": False,
                },
                "route": "deny",
            }
        prepared.append(
            {
                "tool_id": spec.tool_id,
                "arguments": arguments,
                "idempotency_key": key,
                "external_disclosure": external_disclosure,
            }
        )
    return {"parallel_calls": prepared, "route": "ok"}


@node("dispatch_parallel_actions")
async def dispatch_parallel_actions(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    step = state["active_step"]
    assert step is not None
    actions = tasks.dispatch_action_batch(
        deps.database,
        task_id=task.task_id,
        step_id=step.step_id,
        calls=state["parallel_calls"],
        trace_id=state["trace_id"],
    )
    route = "fanout" if all(action.status == "pending" for action in actions) else "replay"
    return {
        "parallel_actions": actions,
        "parallel_results": {"__reset__": {}},
        "route": route,
    }


def _fanout_parallel_actions(state: IterationState):
    """Map a durable batch to one LangGraph branch per action."""
    route = state["route"]
    if route == "__error__":
        return "error"
    if route == "replay":
        return "graph_end"
    if route != "fanout":
        raise ValueError(f"invalid parallel dispatch route: {route}")
    return [
        Send(
            "execute_parallel_action",
            {
                "task_id": state["task_id"],
                "trace_id": state["trace_id"],
                "parallel_action_id": action.action_id,
            },
        )
        for action in state["parallel_actions"]
    ]


async def execute_parallel_action(state: IterationState, config: RunnableConfig) -> dict[str, Any]:
    """Execute one already-durable read branch without model or store finalization."""
    deps = deps_of(config)
    action_id = state["parallel_action_id"]
    try:
        action = tasks.get_action(deps.database, action_id)
        task = tasks.get(deps.database, action.task_id)
        result = await deps.gateway.execute(
            action.tool_id,
            action.arguments,
            allowed_tools={action.tool_id},
            trace_id=state["trace_id"],
            session_id=task.session_id,
            action_id=action.action_id,
            task_id=action.task_id,
            idempotency_key=action.idempotency_key,
        )
    except GraphBubbleUp:
        raise
    except Exception as error:
        # Let every sibling settle, then route the exact first failure through
        # the graph's ordinary error terminal. Ordinary tool failures are
        # ToolResult values and are finalized as receipts instead.
        deps.parallel_failures[action_id] = error
        return {
            "parallel_results": {action_id: {"fatal": True, "error_type": type(error).__name__}}
        }
    return {
        "parallel_results": {
            action_id: {
                "ok": result.ok,
                "receipt": result.receipt(),
            }
        }
    }


@node("finalize_parallel_actions")
async def finalize_parallel_actions(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    actions = state["parallel_actions"]
    for action in actions:
        failure = deps.parallel_failures.get(action.action_id)
        if failure is not None:
            raise failure
    results = {action.action_id: state["parallel_results"][action.action_id] for action in actions}
    batch_id = actions[0].batch_id
    if batch_id is None:
        raise ValueError("parallel action is missing its batch identity")
    completed_actions = tasks.complete_action_batch(
        deps.database,
        batch_id,
        results=results,
        trace_id=state["trace_id"],
    )
    # Source ingestion may call the resident model. Run it only after every
    # receipt is durable and in declared order, never inside fan-out branches.
    for action in completed_actions:
        await ingest_completed_action(
            deps.database,
            deps.llm,
            action,
            settings=deps.ingest_settings,
            trace_id=state["trace_id"],
        )
    if deps.working_memory_settings and deps.working_memory_settings.enabled:
        from harness.memory.working import capture_action_result

        for action in completed_actions:
            try:
                await capture_action_result(
                    deps.database,
                    task_id=state["task_id"],
                    session_id=state["task"].session_id,
                    action_id=action.action_id,
                    step_id=action.step_id,
                    tool_id=action.tool_id,
                    receipt=action.receipt,
                    ok=action.status == "completed",
                    settings=deps.working_memory_settings,
                )
            except Exception:
                tasks.record_event(
                    deps.database,
                    state["task_id"],
                    trace_id=state["trace_id"],
                    event_type="working_memory_capture_failed",
                    payload={},
                )
    observed = [
        value for value in tasks.list_actions(deps.database, state["task_id"]) if value.receipt
    ]
    repeat = tasks.identical_observation_run(observed)
    if repeat >= 2:
        tasks.record_event(
            deps.database,
            state["task_id"],
            trace_id=state["trace_id"],
            event_type="loop_detected",
            payload={"reason": "identical_observation", "repeat": repeat},
        )
    return {"parallel_results": {"__reset__": {}}, "route": "ok"}
