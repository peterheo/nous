"""Bounded semantic-memory retrieval for durable agent tasks."""

from __future__ import annotations

import asyncio

from harness.config import ContextSettings, MemorySettings
from harness.context.assemble import ContextItem
from harness.llm.client import LLMProvider
from harness.memory import retrieval
from harness.memory.sensitivity import contains_sensitive_topic
from harness.store import sessions, tasks
from harness.store.db import Database

DETERMINISTIC_RETRIEVAL_DEADLINE_S = 2.0
RELEVANCE_JUDGE_DEADLINE_S = 15.0
_LOCATION_INTENT_TERMS = (
    "my area",
    "near me",
    "nearby",
    "local weather",
    "weather",
    "forecast",
)


def _retrieval_queries(goal: str, prior_tasks: list[dict[str, object]] | None) -> list[str]:
    queries = [goal]
    lowercase = goal.lower()
    if any(term in lowercase for term in _LOCATION_INTENT_TERMS):
        queries.append("profile home city location residence")
    queries.extend(
        str(value["goal"])
        for value in (prior_tasks or [])[-2:]
        if isinstance(value.get("goal"), str) and value["goal"]
    )
    return list(dict.fromkeys(queries))


async def retrieve_for_task(
    database: Database,
    llm: LLMProvider,
    task: tasks.Task,
    *,
    memory_settings: MemorySettings,
    context_settings: ContextSettings,
    query_prefix: str,
    trace_id: str,
    prior_tasks: list[dict[str, object]] | None = None,
) -> list[ContextItem]:
    """Retrieve goal-relevant facts without making memory availability a task failure."""
    queries = _retrieval_queries(task.goal, prior_tasks)
    try:
        found = await asyncio.wait_for(
            retrieval.search(
                database,
                llm,
                queries=queries,
                settings=memory_settings.model_copy(update={"relevance_judge_enabled": False}),
                token_budget=context_settings.retrieval,
                query_prefix=query_prefix,
                allowed_sensitivity=(
                    {"public", "personal", "sensitive"}
                    if contains_sensitive_topic(task.goal)
                    else None
                ),
                # §6.4: an agent task inherits its originating session's
                # operator-set partition context.
                partition=sessions.partition_of(database, task.session_id),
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

    candidates = list(found)
    degraded_reason: str | None = None
    if memory_settings.relevance_judge_enabled and found:
        try:
            found = await asyncio.wait_for(
                retrieval.judge_relevance(
                    llm, database=database, queries=queries, candidates=found
                ),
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
            degraded_reason = "judge_timeout" if isinstance(error, TimeoutError) else "judge_error"

    admitted_ids = [item.memory.memory_id for item in found]
    admitted = set(admitted_ids)
    tasks.record_event(
        database,
        task.task_id,
        trace_id=trace_id,
        event_type="memory_retrieval_completed",
        payload={
            "candidate_memory_ids": [item.memory.memory_id for item in candidates],
            "admitted_memory_ids": admitted_ids,
            "rejected_memory_ids": [
                item.memory.memory_id
                for item in candidates
                if item.memory.memory_id not in admitted
            ],
            **({"degraded_reason": degraded_reason} if degraded_reason else {}),
        },
    )

    rendered = retrieval.context_contents(database, [item.memory for item in found])
    return [
        ContextItem(
            "retrieved_memory",
            item.memory.memory_id,
            rendered[item.memory.memory_id],
        )
        for item in found
    ]
