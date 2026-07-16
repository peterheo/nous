"""Bounded semantic-memory retrieval for durable agent tasks."""

from __future__ import annotations

import asyncio

from harness.config import ContextSettings, MemorySettings
from harness.context.assemble import ContextItem
from harness.llm.client import LLMProvider
from harness.memory import retrieval
from harness.store import tasks
from harness.store.db import Database

DETERMINISTIC_RETRIEVAL_DEADLINE_S = 2.0
RELEVANCE_JUDGE_DEADLINE_S = 15.0


async def retrieve_for_task(
    database: Database,
    llm: LLMProvider,
    task: tasks.Task,
    *,
    memory_settings: MemorySettings,
    context_settings: ContextSettings,
    query_prefix: str,
    trace_id: str,
) -> list[ContextItem]:
    """Retrieve goal-relevant facts without making memory availability a task failure."""
    queries = [task.goal]
    try:
        found = await asyncio.wait_for(
            retrieval.search(
                database,
                llm,
                queries=queries,
                settings=memory_settings.model_copy(update={"relevance_judge_enabled": False}),
                token_budget=context_settings.retrieval,
                query_prefix=query_prefix,
            ),
            timeout=DETERMINISTIC_RETRIEVAL_DEADLINE_S,
        )
    except Exception as error:
        tasks.record_event(
            database,
            task.task_id,
            trace_id=trace_id,
            event_type="degraded_retrieval",
            payload={
                "reason": "timeout" if isinstance(error, TimeoutError) else "error",
                "scope": "agent",
            },
        )
        return []

    if memory_settings.relevance_judge_enabled and found:
        try:
            found = await asyncio.wait_for(
                retrieval.judge_relevance(llm, queries=queries, candidates=found),
                timeout=RELEVANCE_JUDGE_DEADLINE_S,
            )
        except Exception as error:
            # Match chat retrieval's fail-open policy: bounded pre-judge
            # candidates are safer than silent loss of task memory.
            tasks.record_event(
                database,
                task.task_id,
                trace_id=trace_id,
                event_type="degraded_retrieval",
                payload={
                    "reason": "judge_timeout" if isinstance(error, TimeoutError) else "judge_error",
                    "scope": "agent",
                },
            )

    return [
        ContextItem(
            "retrieved_memory",
            item.memory.memory_id,
            f"{item.memory.subject_key}: {item.memory.value}",
        )
        for item in found
    ]
