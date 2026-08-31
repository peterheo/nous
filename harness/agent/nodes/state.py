"""Graph state, iteration-scoped deps, and the shared node/routing plumbing."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphBubbleUp

from harness.config import (
    CodeSettings,
    ContextSettings,
    IngestSettings,
    MemorySettings,
    WorkingMemorySettings,
)
from harness.context.assemble import ContextItem
from harness.llm.client import LLMProvider, Message
from harness.store import tasks
from harness.store.db import Database
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry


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
    working_memory_settings: WorkingMemorySettings | None = None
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
    # --- Identity (graph entry / caller) ---
    task_id: str
    trace_id: str

    # --- Task snapshot (load_task, select_step, plan_task) ---
    task: tasks.Task
    task_version: int
    steps: list[tasks.PlanStep]
    active_step: tasks.PlanStep | None

    # --- Retrieval (load_context, retrieve_context_parallel) ---
    prior_tasks: list[dict[str, object]]
    retrieved_memories: list[ContextItem]
    core_memory: str | None
    recent_context: list[dict[str, object]]

    # --- Working memory (retrieve_context_parallel) ---
    working_memory: list[ContextItem]

    # --- Observations (load_observations) ---
    observed: list[tasks.Action]

    # --- Decision prep (prepare_decision, evaluate_completion) ---
    all_steps_complete: bool
    active_step_ready: bool
    callable_tools: list[str]
    criteria: tuple[list[dict[str, Any]], list[int]] | None
    messages: list[Message]

    # --- Decision output (decide) ---
    decision: dict[str, Any] | None
    invalid_reason: str

    # --- Single-call dispatch (tool_admission, prepare_dispatch, dispatch_action) ---
    arguments: dict[str, Any]
    arg_hash: str
    repeats: int
    intent_hash: str | None
    prior_state: dict[str, Any] | None
    requires_confirmation: bool
    external_disclosure: dict[str, object] | None
    idempotency_key: str
    action: tasks.Action | None

    # --- Parallel dispatch (parallel_tool_admission, dispatch/execute/finalize) ---
    parallel_calls: list[dict[str, Any]]
    parallel_actions: list[tasks.Action]
    parallel_action_id: str
    parallel_results: Annotated[dict[str, dict[str, Any]], _merge_parallel_results]

    # --- Reconciliation (verify_external_action) ---
    reconciliation: dict[str, Any] | None

    # --- Denial (tool_admission, prepare_dispatch, dispatch_action, parallel_tool_admission) ---
    denial: dict[str, Any] | None

    # --- Failure and routing (multiple nodes, node decorator) ---
    fail_reason: str | None
    route: str
    error_node: str | None
    error_type: str | None


def deps_of(config: RunnableConfig) -> IterationDeps:
    return config["configurable"]["deps"]


def node(name: str):
    """Turn uncaught node failures into an explicit edge without swallowing them."""

    def decorate(function):
        async def run(state: IterationState, config: RunnableConfig) -> dict[str, Any]:
            deps = deps_of(config)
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


async def route(state: IterationState) -> str:
    """The graph's only router; routing is always a pure state lookup."""
    return state["route"]
