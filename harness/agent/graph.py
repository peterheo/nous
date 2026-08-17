"""Explicit LangGraph orchestration for one durable agent iteration."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Annotated, Any, TypedDict
from urllib.parse import urlsplit

from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from harness.agent import plan, validators
from harness.agent.checkpoint import NousSQLiteSaver
from harness.agent.context import assemble_agent_context
from harness.agent.execution import (
    active_step_hint,
    argument_denial_details,
    budget_failure,
    build_decision_instruction,
    deny_decision_or_revise,
    evaluate_criteria,
    execute_action,
    fingerprint_count,
    ingest_completed_action,
    prepare_write,
    record_edit_match_shadow,
    write_preconditions,
)
from harness.agent.memory import retrieve_for_task
from harness.agent.schema import (
    DECISION_SCHEMA,
    DECISION_SCHEMA_NAME,
    SchemaValueError,
    decision_repair_guidance,
    validate_decision_document,
)
from harness.agent.snapshot import (
    MUTATING_PROJECT_TOOLS,
    SnapshotUnavailable,
    ensure_snapshot,
)
from harness.config import CodeSettings, ContextSettings, IngestSettings, MemorySettings
from harness.context.assemble import ContextItem
from harness.llm.client import LLMProvider, Message, StructuredOutputError, TruncatedOutputError
from harness.store import core, events, jobs, sessions, tasks
from harness.store.db import Database
from harness.temporal import relative_calendar_year_error
from harness.tools.code import MUTATING_FILE_TOOLS
from harness.tools.gateway import ToolGateway
from harness.tools.receipts import receipt_envelope
from harness.tools.registry import (
    ArgumentsInvalidError,
    ToolInputError,
    ToolRegistry,
    ToolSpec,
)


@dataclass(slots=True)
class IterationDeps:
    """Runtime-only handles; these never enter graph state."""

    database: Database
    llm: LLMProvider
    registry: ToolRegistry
    gateway: ToolGateway
    context_settings: ContextSettings
    memory_settings: MemorySettings | None
    embedding_query_prefix: str
    ingest_settings: IngestSettings | None
    code_settings: CodeSettings | None = None
    failure: BaseException | None = None
    parallel_failures: dict[str, BaseException] = field(default_factory=dict)


def _merge_parallel_results(
    current: dict[str, dict[str, Any]],
    update: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Merge fan-out receipts, with an explicit reset at each new batch."""
    if "__reset__" in update:
        return {}
    overlap = set(current).intersection(update)
    if overlap:
        raise ValueError(f"duplicate parallel result: {sorted(overlap)[0]}")
    return current | update


class IterationState(TypedDict, total=False):
    task_id: str
    trace_id: str
    task: tasks.Task
    task_version: int
    steps: list[tasks.PlanStep]
    observed: list[tasks.Action]
    active_step: tasks.PlanStep | None
    action: tasks.Action | None
    parallel_calls: list[dict[str, Any]]
    parallel_actions: list[tasks.Action]
    parallel_action_id: str
    parallel_results: Annotated[dict[str, dict[str, Any]], _merge_parallel_results]
    reconciliation: dict[str, Any] | None
    prior_tasks: list[dict[str, object]]
    retrieved_memories: list[ContextItem]
    core_memory: str | None
    recent_context: list[dict[str, object]]
    all_steps_complete: bool
    active_step_ready: bool
    callable_tools: list[str]
    criteria: tuple[list[dict[str, Any]], list[int]] | None
    messages: list[Message]
    decision: dict[str, Any] | None
    invalid_reason: str
    arguments: dict[str, Any]
    arg_hash: str
    repeats: int
    intent_hash: str | None
    prior_state: dict[str, Any] | None
    requires_confirmation: bool
    external_disclosure: dict[str, object] | None
    idempotency_key: str
    denial: dict[str, Any] | None
    fail_reason: str | None
    route: str
    error_node: str | None
    error_type: str | None


def _deps(config: RunnableConfig) -> IterationDeps:
    return config["configurable"]["deps"]


def _node(name: str):
    """Turn uncaught node failures into an explicit edge without swallowing them."""

    def decorate(function):
        async def run(state: IterationState, config: RunnableConfig) -> dict[str, Any]:
            deps = _deps(config)
            try:
                # No version assertion here: `task_version` is written from the
                # same snapshot as `task`, so comparing them only ever restated
                # one assignment. Stale-write protection is the store's, through
                # `tasks.transition(expected_version=...)`, which is checked
                # against the row rather than against state.
                return await function(state, deps)
            except GraphBubbleUp:
                # Interrupts and other graph-control exceptions must reach the
                # runtime; converting one into an error edge destroys resume.
                raise
            except Exception as exc:
                deps.failure = exc
                return {
                    "route": "__error__",
                    "error_node": name,
                    "error_type": type(exc).__name__,
                }

        return run

    return decorate


async def _route(state: IterationState) -> str:
    """The graph's only router; routing is always a pure state lookup."""
    return state["route"]


@_node("load_task")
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


@_node("budget_guard")
async def budget_guard(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    if budget_failure(deps.database, state["task"], trace_id=state["trace_id"]):
        return {"route": "end"}
    return {"route": "pending_action" if state["task"].pending_action_id is not None else "ok"}


@_node("load_pending_action")
async def load_pending_action(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    action = tasks.get_action(deps.database, task.pending_action_id or "")
    spec = deps.registry.get(action.tool_id)
    if (
        task.status == "waiting_for_external_condition"
        and spec is not None
        and spec.receipt_class == "verifiable"
        and spec.side_effect_level == "external"
    ):
        route = "verify_external"
    else:
        route = "end"
    return {"action": action, "route": route}


@_node("verify_external_action")
async def verify_external_action(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    try:
        reconciliation = await deps.gateway.verify_action(
            state["action"],
            trace_id=state["trace_id"],
            session_id=state["task"].session_id,
        )
    except Exception:
        return {"route": "verify_unavailable"}
    return {
        "reconciliation": reconciliation,
        "route": "pending" if reconciliation["verdict"] == "pending" else "resolved",
    }


@_node("record_external_verdict")
async def record_external_verdict(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    reconciliation = state["reconciliation"]
    assert reconciliation is not None
    action = state["action"]
    assert action is not None
    spec = deps.registry.get(action.tool_id)
    assert spec is not None
    ok = reconciliation["verdict"] == "completed"
    # `output` is empty here on either verdict, and that is not the loss it
    # looks like: this node resolves an action parked in an earlier iteration,
    # and BUILD_SPEC_PHASE4 §5.1 writes a receipt only together with
    # reconciliation evidence — so the call's own payload was never persisted
    # and no longer exists to record. A criterion on a parked-then-verified
    # mutation addresses `latest.ok` or `latest.reconciliation.<field>`.
    tasks.complete_action(
        deps.database,
        action.action_id,
        receipt=receipt_envelope(
            tool_id=action.tool_id,
            ok=ok,
            error=None if ok else "effect_not_observed",
            reconciliation=reconciliation["evidence"],
        ),
        ok=ok,
        trace_id=state["trace_id"],
        distill_action=(spec.memory_distillation is not None),
    )
    return {"route": "ok"}


@_node("load_context")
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


@_node("retrieve_context_parallel")
async def retrieve_context_parallel(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    """Load independent context concurrently with one model-bearing branch.

    Semantic retrieval owns the only possible embed/judge calls. Core memory
    and recent observations are read-only SQLite work dispatched to worker
    threads, so this node never creates concurrent model calls. Results are
    awaited and assigned in the fixed context-assembly order, independent of
    completion order.
    """
    route = state["route"]
    if route == "plan":
        return {
            "retrieved_memories": await _semantic_context(state, deps),
            "core_memory": None,
            "recent_context": [],
            "route": route,
        }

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


@_node("plan_task")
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


@_node("load_observations")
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


@_node("select_step")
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


def _step_tool_dispatch_limit(task: tasks.Task) -> int:
    """Budgets are snapshotted per task, so tasks created before this existed
    have no entry. Fall back to the shipped default rather than to no limit."""
    return int(task.budgets.get("max_step_tool_dispatches", 6))


def _callable_step_tools(
    database: Database, task: tasks.Task, step: tasks.PlanStep | None
) -> list[str]:
    """The step's tools, minus any it has already re-decided to its limit.

    Narrowing only — `tools/gateway.py` still enforces the full step allowlist,
    so this can withdraw authority and never grant it. Withdrawing one tool
    rather than blocking the step is the point: a search step that has searched
    six times still has its fetch fallback, which is the move it should have
    made. When nothing is left, the decision gate below requires complete_step
    or revise_plan.
    """
    if step is None:
        return []
    limit = _step_tool_dispatch_limit(task)
    counted = tasks.step_tool_dispatches(database, task.task_id, step.step_id)
    return [tool_id for tool_id in step.tools if counted.get(tool_id, 0) < limit]


def _repetition_already_recorded(
    database: Database, task_id: str, step_id: str, tool_id: str
) -> bool:
    return any(
        event.task_id == task_id
        and event.payload.get("reason") == "step_tool_repetition"
        and event.payload.get("step_id") == step_id
        and event.payload.get("tool_id") == tool_id
        for event in events.list_by_types(database, ("loop_detected",))
    )


def _withdrawn_tools(state: IterationState, candidate: dict[str, Any]) -> list[str]:
    """Tools of this step that it may no longer re-decide.

    Strictly the step's own tools minus what is still callable. A tool the step
    never had is not withdrawn — it is disallowed, which is a different verdict
    reached through `action_denied` with its strike and its audit event, and
    intercepting it here would silently replace one refusal with another.
    """
    step = state.get("active_step")
    if step is None:
        return []
    withdrawn = set(step.tools) - set(state.get("callable_tools") or [])
    named = (
        [candidate["tool_id"]]
        if candidate.get("tool_id")
        else [call["tool_id"] for call in (candidate.get("calls") or []) if call.get("tool_id")]
    )
    return [tool_id for tool_id in named if tool_id in withdrawn]


@_node("prepare_decision")
async def prepare_decision(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    step = state["active_step"]
    steps = state["steps"]
    all_steps_complete = bool(steps) and all(
        value.status in {"completed", "skipped"} for value in steps
    )
    criteria = None
    # The lineage-aware test, matching `refuse_completion` below and the
    # scoping `evaluate_criteria` uses. The literal `action.step_id ==
    # step.step_id` it replaces disagreed with both after a revision, so a step
    # whose criteria were already satisfied was presented as not ready.
    has_observation = step is not None and validators.has_step_observation(
        deps.database, task_id=state["task_id"], step_id=step.step_id
    )
    if step is not None and has_observation:
        criteria = evaluate_criteria(
            deps.database, state["task_id"], step, deps.gateway.workspace, deps.gateway.registry
        )
    active_step_ready = step is not None and has_observation and not criteria[0]
    callable_tools = _callable_step_tools(deps.database, task, step)
    # Recorded here rather than at dispatch: `call_tool` and `call_tools` settle
    # through different nodes, and an emission on only one of them would report
    # single calls and miss batched ones. Guarded so a withdrawal that persists
    # across iterations is stated once, not every iteration — these events feed
    # the observation window, and filling it with repeats is the fault two
    # commits ago.
    if step is not None:
        for tool_id in step.tools:
            if tool_id in callable_tools or _repetition_already_recorded(
                deps.database, state["task_id"], step.step_id, tool_id
            ):
                continue
            tasks.record_event(
                deps.database,
                state["task_id"],
                trace_id=state["trace_id"],
                event_type="loop_detected",
                payload={
                    "reason": "step_tool_repetition",
                    "tool_id": tool_id,
                    "step_id": step.step_id,
                    "dispatches": _step_tool_dispatch_limit(task),
                },
            )
    instruction = build_decision_instruction(
        all_steps_complete=all_steps_complete,
        active_step_ready=active_step_ready,
        parallel_tool_ids=[
            tool_id
            for tool_id in callable_tools
            if (
                deps.registry.get(tool_id) is not None and deps.registry.get(tool_id).parallel_safe  # type: ignore[union-attr]
            )
        ],
    )
    messages = assemble_agent_context(
        settings=deps.context_settings,
        task=task,
        steps=steps,
        tool_schemas=deps.registry.schemas(callable_tools),
        capability_catalog=deps.registry.capability_catalog(
            allowed_tools=set(
                plan.allowed_tool_ids(deps.registry, task.goal, project_id=task.project_id)
            )
        ),
        core_memory=state["core_memory"],
        retrieved_memories=state["retrieved_memories"],
        prior_tasks=state["prior_tasks"],
        observations=state["recent_context"],
        instruction=instruction,
    )
    return {
        "all_steps_complete": all_steps_complete,
        "active_step_ready": active_step_ready,
        "callable_tools": callable_tools,
        "criteria": criteria,
        "messages": messages,
        "route": "ok",
    }


def _illegal_for_state(state: IterationState, candidate: dict[str, Any]) -> str | None:
    """Decisions the schema permits but this iteration's state does not.

    Each returns the identifier `decision_repair_guidance` renders, so every
    rejection reaches the model as the move it should make instead.
    """
    decision = candidate["decision"]
    if state["all_steps_complete"]:
        if decision == "complete_step":
            return "all_steps_complete_requires_finish"
        if decision not in {"finish", "revise_plan"}:
            return "all_steps_complete_requires_finish_or_revise"
    if state["active_step_ready"] and decision == "finish":
        return "active_step_satisfied_requires_complete_step"
    # A tool this step has already re-decided to its limit is withdrawn for the
    # rest of the step; rewording its arguments does not bring it back.
    if _withdrawn_tools(state, candidate):
        return (
            "step_tool_repeated"
            if state.get("callable_tools")
            else "step_tools_spent_requires_complete_or_revise"
        )
    return None


@_node("decide")
async def decide(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    # A stable identifier throughout: the event records it, and the retry prompt
    # renders it through `decision_repair_guidance` so the model is told what to
    # do differently rather than handed the identifier itself.
    invalid_reason = "decision_schema_mismatch"
    decision_tokens = int(state["task"].budgets["max_output_tokens_decision"])
    if state["all_steps_complete"]:
        decision_tokens = int(
            state["task"].budgets.get("max_output_tokens_finish", decision_tokens)
        )
    for attempt in range(2):
        call_messages = state["messages"]
        if attempt:
            call_messages = [
                *state["messages"],
                {
                    "role": "user",
                    "content": (
                        "Your previous decision was rejected: "
                        f"{decision_repair_guidance(invalid_reason)}. "
                        "Return one corrected object matching the same decision schema."
                    ),
                },
            ]
        try:
            raw = await deps.llm.chat_structured(
                call_messages,
                schema_name=DECISION_SCHEMA_NAME,
                schema=DECISION_SCHEMA,
                max_output_tokens=decision_tokens,
            )
            candidate = validate_decision_document(raw)
            illegal = _illegal_for_state(state, candidate)
            if illegal is not None:
                raise SchemaValueError(illegal)
            return {
                "decision": candidate,
                "invalid_reason": invalid_reason,
                "route": "decided",
            }
        except TruncatedOutputError:
            invalid_reason = "output_truncated"
        except StructuredOutputError:
            invalid_reason = "invalid_json"
        except SchemaValueError as error:
            invalid_reason = str(error)
    return {"decision": None, "invalid_reason": invalid_reason, "route": "invalid"}


@_node("record_decision_failure")
async def record_decision_failure(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    tasks.record_strike(
        deps.database,
        state["task_id"],
        trace_id=state["trace_id"],
        event_type="invalid_decision_output",
        payload={
            "reason": state["invalid_reason"],
            # The repair text the model was actually given. Diagnosing a strike
            # means reading what it was told, not just what it did wrong.
            "guidance": decision_repair_guidance(state["invalid_reason"]),
            "schema": DECISION_SCHEMA_NAME,
        },
    )
    return {"route": "ok"}


@_node("dispatch_decision")
async def dispatch_decision(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    del deps
    decision = state["decision"]
    assert decision is not None
    kind = decision["decision"]
    step = state["active_step"]
    directed_elsewhere = step is None or (
        decision.get("step_id") and decision["step_id"] != step.step_id
    )
    if kind in {"call_tool", "call_tools"}:
        route = "deny_step_not_active" if directed_elsewhere else kind
    elif kind == "complete_step":
        route = "refuse_complete_step" if directed_elsewhere else "complete_step"
    elif kind == "revise_plan":
        route = "revise_plan"
    elif kind == "ask_user":
        route = "ask_user"
    elif kind == "finish":
        incomplete = [
            value for value in state["steps"] if value.status not in {"completed", "skipped"}
        ]
        route = "refuse_finish" if not state["steps"] or incomplete else "finish"
    else:
        route = "fail"
    update: dict[str, Any] = {"route": route}
    if route == "fail":
        update["fail_reason"] = decision["message"]
    return update


@_node("deny_step_not_active")
async def deny_step_not_active(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    assert state["decision"] is not None
    decision = state["decision"]
    tool_id = (
        decision["tool_id"]
        if decision["decision"] == "call_tool"
        else decision["calls"][0]["tool_id"]
    )
    tasks.deny_decision(
        deps.database,
        state["task_id"],
        trace_id=state["trace_id"],
        tool_id=tool_id,
        reason="step_not_active",
        details=active_step_hint(state["active_step"]),
    )
    return {"route": "ok"}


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


@_node("parallel_tool_admission")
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


@_node("tool_admission")
async def tool_admission(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    step = state["active_step"]
    decision = state["decision"]
    assert step is not None and decision is not None
    tool_id = decision["tool_id"]
    if tool_id not in step.tools:
        # Name the step's own tools. A denial that says only what was refused
        # leaves the model to guess again or give up, which is what
        # task_0a92419c did one decision later (2026-07-29).
        return {
            "denial": {
                "tool_id": tool_id,
                "reason": "tool_not_allowed",
                "revisable": True,
                "details": {"allowed_tools": sorted(step.tools)},
            },
            "route": "deny",
        }
    try:
        spec, arguments = deps.gateway.prepare(
            tool_id, decision["arguments"], allowed_tools=set(step.tools)
        )
    except ArgumentsInvalidError as error:
        # Same reason the branch above names the step's tools: a denial that
        # states only what was refused leaves the identical call as the model's
        # only move, and three of those end the task.
        return {
            "denial": {
                "tool_id": tool_id,
                "reason": str(error),
                "revisable": True,
                "details": argument_denial_details(deps.registry.get(tool_id), str(error)),
            },
            "route": "deny",
        }
    if spec.mcp_tool_name in {"create_event", "list_events", "update_event"}:
        temporal_error = relative_calendar_year_error(
            arguments,
            goals=[
                *(str(value.get("goal", "")) for value in state["prior_tasks"][-2:]),
                task.goal,
            ],
        )
        if temporal_error is not None:
            return {
                "denial": {"tool_id": tool_id, "reason": temporal_error, "revisable": False},
                "route": "deny",
            }
    if spec.side_effect_level != "none" and not write_preconditions(deps.database, task, step):
        return {
            "denial": {
                "tool_id": tool_id,
                "reason": "gating_criterion_unmet",
                "revisable": False,
            },
            "route": "deny",
        }
    arg_hash = tasks.arguments_hash(arguments)
    repeats = fingerprint_count(
        deps.database,
        task.task_id,
        tool_id,
        arg_hash,
        ignored_arguments=spec.generated_id_params,
    )
    if spec.receipt_class == "fire_and_forget" and repeats:
        return {
            "denial": {
                "tool_id": tool_id,
                "reason": "fire_and_forget_retry_forbidden",
                "revisable": False,
            },
            "route": "deny",
        }
    return {
        "arguments": arguments,
        "arg_hash": arg_hash,
        "repeats": repeats,
        "route": "ok",
    }


@_node("repeat_guard")
async def repeat_guard(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    decision = state["decision"]
    assert decision is not None
    spec = deps.registry.get(decision["tool_id"])
    assert spec is not None
    repeats = state["repeats"]
    if repeats >= 2:
        tasks.record_event(
            deps.database,
            state["task_id"],
            trace_id=state["trace_id"],
            event_type="loop_detected",
            payload={
                "arguments_hash": state["arg_hash"],
                "repeat": repeats + 1,
                "tool_id": spec.tool_id,
            },
        )
    if repeats >= 3:
        current = tasks.get(deps.database, state["task_id"])
        if int(current.spent.get("revisions", 0)) < int(current.budgets["max_plan_revisions"]):
            return {"route": "revise"}
        return {"route": "fail", "fail_reason": "repeated action loop"}
    return {"route": "ok"}


def _project_preconditions(
    deps: IterationDeps, task: tasks.Task, tool_id: str, trace_id: str
) -> dict[str, Any] | None:
    """Everything a project task owes before it may change its tree.

    Two checks, and they end differently on purpose.

    The command budget is a *denial*: revisable, because there is a legal move
    left — complete the step on the evidence gathered, or revise toward a route
    needing fewer commands. It counts this task's own action rows rather than
    session history, which is the distinction the chat origination cap got
    wrong.

    A missing snapshot **fails the task** (§5.1 contract 1). There is no legal
    alternative to offer: without a branch and a base commit the work would be
    unreviewable and unrevertible, and an unrevertible edit is worse than a
    task that did not run.
    """
    if tool_id == "run_command" and deps.code_settings is not None:
        spent = tasks.tool_action_count(deps.database, task.task_id, tool_id)
        if spent >= deps.code_settings.max_commands_per_task:
            return {
                "denial": {
                    "tool_id": tool_id,
                    "reason": "command_budget_exhausted",
                    "revisable": True,
                },
                "route": "deny",
            }
    if task.project_id is None or tool_id not in MUTATING_PROJECT_TOOLS:
        return None
    try:
        ensure_snapshot(deps.database, task, trace_id=trace_id)
    except SnapshotUnavailable as error:
        return {"route": "fail", "fail_reason": f"snapshot unavailable: {error}"}
    return None


def _prepare_file_mutation(
    deps: IterationDeps,
    state: IterationState,
    task: tasks.Task,
    tool_id: str,
    arguments: dict[str, Any],
) -> tuple[tuple[str | None, dict[str, Any] | None, bool], dict[str, Any] | None]:
    """Capture prior state and intent for a write or an edit, or deny.

    The two failure kinds are deliberately different. A named input fault is
    *revisable* -- `edit_no_match` means "quote more lines", not "this tool is
    broken" -- and it also records what a relaxed matcher would have done, so
    the exact-match decision is settled from evidence. A policy denial is not
    revisable: rewording will not make the path legal.
    """
    try:
        return prepare_write(deps.database, deps.gateway, task, arguments, tool_id), None
    except ToolInputError as error:
        record_edit_match_shadow(
            deps.database,
            task=task,
            arguments=arguments,
            gateway=deps.gateway,
            reason=error.reason,
            trace_id=state["trace_id"],
        )
        return (None, None, False), {
            "denial": {
                "tool_id": tool_id,
                "reason": f"invalid_input:{error.reason}",
                "revisable": True,
            },
            "route": "deny",
        }
    except (ArgumentsInvalidError, OSError) as error:
        return (None, None, False), {
            "denial": {
                "tool_id": tool_id,
                "reason": str(error) or "write_policy_denied",
                "revisable": False,
            },
            "route": "deny",
        }


@_node("prepare_dispatch")
async def prepare_dispatch(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    step = state["active_step"]
    decision = state["decision"]
    assert decision is not None
    spec = deps.registry.get(decision["tool_id"])
    assert step is not None and spec is not None
    tool_id = spec.tool_id
    arguments = state["arguments"]
    intent_hash = None
    prior_state = None
    requires_confirmation = False
    blocked = _project_preconditions(deps, task, tool_id, state["trace_id"])
    if blocked is not None:
        return blocked
    if tool_id in MUTATING_FILE_TOOLS:
        prepared, denial = _prepare_file_mutation(deps, state, task, tool_id, arguments)
        if denial is not None:
            return denial
        intent_hash, prior_state, requires_confirmation = prepared
    if spec.confirmation_policy == "always":
        requires_confirmation = True
    external_disclosure = None
    if spec.side_effect_level == "external":
        host = spec.hosts[0]
        if tool_id == "web_fetch":
            host = urlsplit(arguments["url"]).hostname or ""
            if host not in spec.hosts:
                return {
                    "denial": {
                        "tool_id": tool_id,
                        "reason": "host_not_allowed",
                        "revisable": True,
                    },
                    "route": "deny",
                }
        external_disclosure = spec.disclosure(
            host=host,
            opt_in_source=("confirmation" if requires_confirmation else "config:egress.enabled"),
        )
    current_plan = tasks.get_plan(deps.database, task.plan_id or "")
    if current_plan is None:
        raise ValueError("task has no committed plan")
    attempt = tasks.action_attempt(deps.database, task.task_id, step.step_id)
    key = f"{task.task_id}:{current_plan.version}:{step.seq}:{attempt}"
    try:
        arguments = deps.registry.bind_idempotency_arguments(tool_id, arguments, key)
    except ArgumentsInvalidError as error:
        return {
            "denial": {"tool_id": tool_id, "reason": str(error), "revisable": False},
            "route": "deny",
        }
    return {
        "arguments": arguments,
        "intent_hash": intent_hash,
        "prior_state": prior_state,
        "requires_confirmation": requires_confirmation,
        "external_disclosure": external_disclosure,
        "idempotency_key": key,
        "route": "ok",
    }


@_node("dispatch_action")
async def dispatch_action(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    step = state["active_step"]
    decision = state["decision"]
    assert decision is not None
    spec = deps.registry.get(decision["tool_id"])
    assert step is not None and spec is not None
    try:
        action = tasks.dispatch_action(
            deps.database,
            task_id=task.task_id,
            step_id=step.step_id,
            tool_id=spec.tool_id,
            arguments=state["arguments"],
            idempotency_key=state["idempotency_key"],
            trace_id=state["trace_id"],
            intent_hash=state["intent_hash"],
            prior_state=state["prior_state"],
            requires_confirmation=state["requires_confirmation"],
            prior_state_loader=(
                (
                    lambda: prepare_write(
                        deps.database, deps.gateway, task, state["arguments"], spec.tool_id
                    )[1:]
                )
                if spec.tool_id in MUTATING_FILE_TOOLS
                else None
            ),
            external_disclosure=state["external_disclosure"],
            standing_grant=deps.gateway.standing_grant,
        )
    except (ArgumentsInvalidError, OSError) as error:
        return {
            "denial": {
                "tool_id": spec.tool_id,
                "reason": str(error) or "write_policy_denied",
                "revisable": False,
            },
            "route": "deny",
        }
    if action.status != "pending":
        route = "replay"
    elif action.requires_confirmation:
        resumed = interrupt(
            {
                "action_id": action.action_id,
                "tool_id": action.tool_id,
                "disclosure": state["external_disclosure"],
            }
        )
        if not isinstance(resumed, dict) or resumed.get("action_id") != action.action_id:
            raise ValueError("graph resume does not match the interrupted action")
        action = tasks.get_action(deps.database, action.action_id)
        current = tasks.get(deps.database, task.task_id)
        if (
            action.status != "pending"
            or action.confirmed_at is None
            or current.status != "running"
            or current.pending_action_id != action.action_id
        ):
            raise ValueError("interrupted action was not durably confirmed")
        route = "ok"
    else:
        route = "ok"
    return {"action": action, "route": route}


@_node("execute_dispatched_action")
async def execute_dispatched_action(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    action = state["action"]
    step = state["active_step"]
    assert action is not None and step is not None
    spec = deps.registry.get(action.tool_id)
    assert spec is not None
    await execute_action(
        deps.database,
        deps.gateway,
        action,
        trace_id=state["trace_id"],
        llm=deps.llm,
        ingest_settings=deps.ingest_settings,
    )
    return {"route": "ok"}


@_node("dispatch_parallel_actions")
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
    deps = _deps(config)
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


@_node("finalize_parallel_actions")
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


@_node("deny_tool_decision")
async def deny_tool_decision(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    denial = state["denial"]
    assert denial is not None
    if denial["revisable"]:
        await deny_decision_or_revise(
            deps.database,
            deps.llm,
            deps.registry,
            state["task"],
            trace_id=state["trace_id"],
            tool_id=denial["tool_id"],
            reason=denial["reason"],
            details=denial.get("details"),
            context_settings=deps.context_settings,
            retrieved_memories=state["retrieved_memories"],
            prior_tasks=state["prior_tasks"],
        )
    else:
        tasks.deny_decision(
            deps.database,
            state["task_id"],
            trace_id=state["trace_id"],
            tool_id=denial["tool_id"],
            reason=denial["reason"],
            details=denial.get("details"),
        )
    return {"route": "ok"}


@_node("refuse_complete_step")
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


@_node("evaluate_completion")
async def evaluate_completion(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    step = state["active_step"]
    assert step is not None
    criteria = state.get("criteria")
    if criteria is None:
        criteria = evaluate_criteria(
            deps.database, state["task_id"], step, deps.gateway.workspace, deps.gateway.registry
        )
    return {"criteria": criteria, "route": "failures" if criteria[0] else "ok"}


@_node("refuse_completion")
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


@_node("commit_step_completion")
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


@_node("revise_plan_gate")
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


@_node("ask_user")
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


@_node("refuse_finish")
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


@_node("complete_task")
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


@_node("revise_plan")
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


@_node("fail_task")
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


def _wire(
    graph: StateGraph,
    source: str,
    routes: dict[str, str],
) -> None:
    normalized = {
        route: "graph_end" if destination == END else destination
        for route, destination in routes.items()
    }
    graph.add_conditional_edges(source, _route, normalized | {"__error__": "error"})


def _build_graph(checkpointer=None):
    """Compile the graph with an optional persistence adapter."""
    graph = StateGraph(IterationState)
    nodes = {
        "load_task": load_task,
        "budget_guard": budget_guard,
        "load_pending_action": load_pending_action,
        "verify_external_action": verify_external_action,
        "record_external_verdict": record_external_verdict,
        "load_context": load_context,
        "retrieve_context_parallel": retrieve_context_parallel,
        "plan_task": plan_task,
        "load_observations": load_observations,
        "select_step": select_step,
        "prepare_decision": prepare_decision,
        "decide": decide,
        "record_decision_failure": record_decision_failure,
        "dispatch_decision": dispatch_decision,
        "deny_step_not_active": deny_step_not_active,
        "parallel_tool_admission": parallel_tool_admission,
        "tool_admission": tool_admission,
        "repeat_guard": repeat_guard,
        "prepare_dispatch": prepare_dispatch,
        "dispatch_action": dispatch_action,
        "execute_dispatched_action": execute_dispatched_action,
        "dispatch_parallel_actions": dispatch_parallel_actions,
        "execute_parallel_action": execute_parallel_action,
        "finalize_parallel_actions": finalize_parallel_actions,
        "deny_tool_decision": deny_tool_decision,
        "refuse_complete_step": refuse_complete_step,
        "evaluate_completion": evaluate_completion,
        "refuse_completion": refuse_completion,
        "commit_step_completion": commit_step_completion,
        "revise_plan_gate": revise_plan_gate,
        "ask_user": ask_user,
        "refuse_finish": refuse_finish,
        "complete_task": complete_task,
        "revise_plan": revise_plan,
        "fail_task": fail_task,
        "error": error,
        "graph_end": graph_end,
    }
    for name, function in nodes.items():
        graph.add_node(name, function)
    graph.add_edge(START, "load_task")
    _wire(graph, "load_task", {"end": END, "ok": "budget_guard"})
    _wire(
        graph,
        "budget_guard",
        {"end": END, "pending_action": "load_pending_action", "ok": "load_context"},
    )
    _wire(
        graph,
        "load_pending_action",
        {
            "verify_external": "verify_external_action",
            "end": END,
        },
    )
    _wire(
        graph,
        "verify_external_action",
        {
            "verify_unavailable": END,
            "pending": END,
            "resolved": "record_external_verdict",
        },
    )
    _wire(graph, "record_external_verdict", {"ok": END})
    _wire(
        graph,
        "load_context",
        {
            "plan": "retrieve_context_parallel",
            "running": "retrieve_context_parallel",
            "end": END,
        },
    )
    _wire(
        graph,
        "retrieve_context_parallel",
        {"plan": "plan_task", "running": "load_observations"},
    )
    _wire(graph, "plan_task", {"ok": END})
    _wire(
        graph,
        "load_observations",
        {"revise": "revise_plan", "fail": "fail_task", "ok": "select_step"},
    )
    _wire(graph, "select_step", {"ok": "prepare_decision"})
    _wire(graph, "prepare_decision", {"ok": "decide"})
    _wire(
        graph,
        "decide",
        {"invalid": "record_decision_failure", "decided": "dispatch_decision"},
    )
    _wire(graph, "record_decision_failure", {"ok": END})
    _wire(
        graph,
        "dispatch_decision",
        {
            "call_tool": "tool_admission",
            "call_tools": "parallel_tool_admission",
            "deny_step_not_active": "deny_step_not_active",
            "complete_step": "evaluate_completion",
            "refuse_complete_step": "refuse_complete_step",
            "revise_plan": "revise_plan_gate",
            "ask_user": "ask_user",
            "finish": "complete_task",
            "refuse_finish": "refuse_finish",
            "fail": "fail_task",
        },
    )
    _wire(graph, "deny_step_not_active", {"ok": END})
    _wire(
        graph,
        "parallel_tool_admission",
        {
            "deny": "deny_tool_decision",
            "revise": "revise_plan",
            "fail": "fail_task",
            "ok": "dispatch_parallel_actions",
        },
    )
    graph.add_conditional_edges(
        "dispatch_parallel_actions",
        _fanout_parallel_actions,
        ["execute_parallel_action", "error", "graph_end"],
    )
    graph.add_edge("execute_parallel_action", "finalize_parallel_actions")
    _wire(graph, "finalize_parallel_actions", {"ok": END})
    _wire(graph, "tool_admission", {"deny": "deny_tool_decision", "ok": "repeat_guard"})
    _wire(
        graph,
        "repeat_guard",
        {"revise": "revise_plan", "fail": "fail_task", "ok": "prepare_dispatch"},
    )
    _wire(
        graph,
        "prepare_dispatch",
        {"deny": "deny_tool_decision", "ok": "dispatch_action"},
    )
    _wire(
        graph,
        "dispatch_action",
        {
            "deny": "deny_tool_decision",
            "replay": END,
            "ok": "execute_dispatched_action",
        },
    )
    _wire(graph, "execute_dispatched_action", {"ok": END})
    _wire(graph, "deny_tool_decision", {"ok": END})
    _wire(graph, "refuse_complete_step", {"ok": END})
    _wire(
        graph,
        "evaluate_completion",
        {"failures": "refuse_completion", "ok": "commit_step_completion"},
    )
    _wire(
        graph,
        "refuse_completion",
        {"revise": "revise_plan", "fail": "fail_task", "ok": END},
    )
    _wire(graph, "commit_step_completion", {"ok": END})
    _wire(
        graph,
        "revise_plan_gate",
        {"exhausted": "fail_task", "ok": "revise_plan"},
    )
    _wire(graph, "ask_user", {"ok": END})
    _wire(graph, "refuse_finish", {"ok": END})
    _wire(graph, "complete_task", {"ok": END})
    _wire(graph, "revise_plan", {"ok": END})
    _wire(graph, "fail_task", {"ok": END})
    graph.add_edge("error", END)
    graph.add_edge("graph_end", END)
    return graph.compile(checkpointer=checkpointer)


@dataclass(frozen=True, slots=True)
class IterationRuntime:
    """The compiled graph for one database and the saver it writes through.

    Compiling is not free and the graph is stateless between invocations, so
    it is reused; the point of holding the saver alongside it is that there is
    exactly one serializer per database. Building a second saver to prepare or
    delete a thread would leave two objects believing they own the same
    checkpoint rows.
    """

    database: Database
    saver: NousSQLiteSaver
    graph: Any


# Production has one database. The bound exists so a long test session cannot
# accumulate a runtime per temporary database; `clear_runtimes` is the explicit
# release used when a test simulates a process restart.
_MAX_RUNTIMES = 8
_RUNTIMES: dict[Database, IterationRuntime] = {}


def runtime_for(database: Database) -> IterationRuntime:
    """Return the durable Stage 2 runtime bound to one Nous database."""
    existing = _RUNTIMES.get(database)
    if existing is not None:
        return existing
    if len(_RUNTIMES) >= _MAX_RUNTIMES:
        del _RUNTIMES[next(iter(_RUNTIMES))]
    saver = NousSQLiteSaver(database)
    runtime = IterationRuntime(
        database=database, saver=saver, graph=_build_graph(checkpointer=saver)
    )
    _RUNTIMES[database] = runtime
    return runtime


def clear_runtimes() -> None:
    """Drop every cached runtime, as a process restart would."""
    _RUNTIMES.clear()
