"""Public entry point for one bounded plan/act/observe iteration.

This module is the facade and nothing else: callers reach the agent through
``run_iteration`` and ``run_and_reschedule``. Orchestration lives in
``graph.py`` and the work each node performs lives in ``execution.py``, so
neither has to import this module back.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from harness.agent.memory import forget_task_retrieval
from harness.config import (
    CodeSettings,
    ContextSettings,
    IngestSettings,
    MemorySettings,
    WorkingMemorySettings,
)
from harness.ids import new_id
from harness.llm.client import LLMProvider
from harness.store import tasks
from harness.store.db import Database
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry

__all__ = ["run_and_reschedule", "run_iteration"]


async def run_iteration(
    database: Database,
    llm: LLMProvider,
    registry: ToolRegistry,
    gateway: ToolGateway,
    *,
    task_id: str,
    context_settings: ContextSettings,
    memory_settings: MemorySettings | None = None,
    embedding_query_prefix: str = "",
    ingest_settings: IngestSettings | None = None,
    code_settings: CodeSettings | None = None,
    working_memory_settings: WorkingMemorySettings | None = None,
    trace_id: str | None = None,
) -> None:
    """Run or resume one durable iteration through the LangGraph runtime."""
    from langgraph.errors import NodeCancelledError
    from langgraph.types import Command

    from harness.agent.checkpoint import CheckpointResumeError
    from harness.agent.graph import IterationDeps, runtime_for

    trace_id = trace_id or new_id("trace")
    deps = IterationDeps(
        database=database,
        llm=llm,
        registry=registry,
        gateway=gateway,
        context_settings=context_settings,
        memory_settings=memory_settings,
        embedding_query_prefix=embedding_query_prefix,
        ingest_settings=ingest_settings,
        code_settings=code_settings,
        working_memory_settings=working_memory_settings,
    )
    runtime = runtime_for(database)
    graph = runtime.graph
    config = {
        "configurable": {"deps": deps, "thread_id": task_id},
        "recursion_limit": 50,
    }
    graph_input: dict[str, str] | Command = {"task_id": task_id, "trace_id": trace_id}
    current = tasks.get(database, task_id)
    if current.status == "waiting_for_tool" and current.pending_action_id is not None:
        # A retry can arrive after the prior worker died between durable
        # dispatch and receipt persistence. Reconcile this task immediately
        # instead of leaving it stranded until the next process restart.
        from harness.agent.recover import reconcile

        reconcile(
            database,
            workspace=gateway.workspace,
            registry=registry,
            task_id=task_id,
            enqueue=False,
        )
        current = tasks.get(database, task_id)
    pending_action = (
        tasks.get_action(database, current.pending_action_id)
        if current.pending_action_id is not None
        else None
    )
    suspended_confirmation = bool(
        pending_action is not None
        and pending_action.status == "pending"
        and pending_action.requires_confirmation
    )
    await runtime.saver.aprepare_thread(task_id, suspended_confirmation=suspended_confirmation)
    if current.status == "running" and current.pending_action_id is not None:
        action = pending_action
        assert action is not None
        if action.requires_confirmation and action.confirmed_at is not None:
            snapshot = await graph.aget_state(config)
            matching_interrupt = any(
                isinstance(item.value, dict) and item.value.get("action_id") == action.action_id
                for item in snapshot.interrupts
            )
            if not matching_interrupt:
                raise CheckpointResumeError(
                    f"confirmed action {action.action_id} has no matching graph interrupt; "
                    "resume refused"
                )
            graph_input = Command(
                resume={"action_id": action.action_id},
                update={"trace_id": trace_id},
            )
    try:
        await graph.ainvoke(graph_input, config=config)
    except NodeCancelledError as error:
        # LangGraph wraps a CancelledError raised by a node body. Preserve the
        # worker contract by restoring the cancellation exception it expects.
        if isinstance(error.__cause__, asyncio.CancelledError):
            raise error.__cause__
        raise
    if deps.failure is not None:
        raise deps.failure
    current = tasks.get(database, task_id)
    if current.status in tasks.TERMINAL_STATUSES:
        # The graph exit stack is complete, so terminal cleanup cannot race a
        # child checkpoint write.
        await asyncio.sleep(0)
        await runtime.saver.adelete_thread(task_id)
        forget_task_retrieval(task_id)


async def run_and_reschedule(
    database: Database,
    llm: LLMProvider,
    registry: ToolRegistry,
    gateway: ToolGateway,
    *,
    task_id: str,
    context_settings: ContextSettings,
    memory_settings: MemorySettings | None = None,
    embedding_query_prefix: str = "",
    ingest_settings: IngestSettings | None = None,
    code_settings: CodeSettings | None = None,
    working_memory_settings: WorkingMemorySettings | None = None,
    trace_id: str,
) -> None:
    await run_iteration(
        database,
        llm,
        registry,
        gateway,
        task_id=task_id,
        context_settings=context_settings,
        memory_settings=memory_settings,
        embedding_query_prefix=embedding_query_prefix,
        ingest_settings=ingest_settings,
        code_settings=code_settings,
        working_memory_settings=working_memory_settings,
        trace_id=trace_id,
    )
    task = tasks.get(database, task_id)
    if task.status == "running" and task.pending_action_id is None:
        tasks.enqueue_step(database, task_id, trace_id=trace_id)
    elif task.status == "waiting_for_external_condition":
        run_after = (datetime.now(UTC) + timedelta(seconds=30)).isoformat().replace("+00:00", "Z")
        tasks.enqueue_step(database, task_id, trace_id=trace_id, run_after=run_after)
