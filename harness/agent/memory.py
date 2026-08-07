"""Bounded semantic-memory retrieval for durable agent tasks."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections import OrderedDict
from typing import Any

from harness.config import ContextSettings, MemorySettings
from harness.context.assemble import ContextItem
from harness.llm.client import LLMProvider
from harness.memory import retrieval
from harness.memory.sensitivity import contains_sensitive_topic
from harness.store import memories, sessions, tasks
from harness.store.db import Database

DETERMINISTIC_RETRIEVAL_DEADLINE_S = 2.0
RELEVANCE_JUDGE_DEADLINE_S = 15.0
# A task's goal is immutable, so every iteration re-ran an identical retrieval:
# 6 per task at 2.2s each, ~20% of an interactive task's wall clock, and in 104
# of 141 live tasks every single one admitted the same memories (measured
# 2026-08-01). The reuse is process-local and advisory — a miss is always safe,
# and a restart simply retrieves again.
_REUSE_LIMIT = 8
_reuse: OrderedDict[str, tuple[str, list[ContextItem], dict[str, Any]]] = OrderedDict()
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


def _reuse_fingerprint(
    database: Database,
    *,
    queries: list[str],
    partition: str,
    allowed_sensitivity: set[str] | None,
    token_budget: int,
    judge_enabled: bool,
) -> str:
    """Cover every input that decides which memories retrieval admits."""
    material = json.dumps(
        {
            "queries": queries,
            "partition": partition,
            "sensitivity": sorted(allowed_sensitivity) if allowed_sensitivity else None,
            "token_budget": token_budget,
            "judge": judge_enabled,
            "corpus": memories.corpus_digest(database),
        },
        sort_keys=True,
    )
    return hashlib.sha256(material.encode()).hexdigest()


def _remember(task_id: str, fingerprint: str, items: list[ContextItem], payload: dict[str, Any]):
    _reuse[task_id] = (fingerprint, items, payload)
    _reuse.move_to_end(task_id)
    while len(_reuse) > _REUSE_LIMIT:
        _reuse.popitem(last=False)


def forget_task_retrieval(task_id: str) -> None:
    """Drop a task's reusable retrieval. Terminal tasks never retrieve again."""
    _reuse.pop(task_id, None)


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
    allowed_sensitivity = (
        {"public", "personal", "sensitive"} if contains_sensitive_topic(task.goal) else None
    )
    # §6.4: an agent task inherits its originating session's operator-set
    # partition context.
    partition = sessions.partition_of(database, task.session_id)
    fingerprint = _reuse_fingerprint(
        database,
        queries=queries,
        partition=partition,
        allowed_sensitivity=allowed_sensitivity,
        token_budget=context_settings.retrieval,
        judge_enabled=memory_settings.relevance_judge_enabled,
    )
    remembered = _reuse.get(task.task_id)
    if remembered is not None and remembered[0] == fingerprint:
        # Reuse is never silent: the audit keeps one event per iteration, so
        # the retrieval boundary that segments a task stays where it was.
        tasks.record_event(
            database,
            task.task_id,
            trace_id=trace_id,
            event_type="memory_retrieval_completed",
            payload={**remembered[2], "cached": True},
        )
        return list(remembered[1])
    try:
        found = await asyncio.wait_for(
            retrieval.search(
                database,
                llm,
                queries=queries,
                settings=memory_settings.model_copy(update={"relevance_judge_enabled": False}),
                token_budget=context_settings.retrieval,
                query_prefix=query_prefix,
                allowed_sensitivity=allowed_sensitivity,
                partition=partition,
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
    payload = {
        "candidate_memory_ids": [item.memory.memory_id for item in candidates],
        "admitted_memory_ids": admitted_ids,
        "rejected_memory_ids": [
            item.memory.memory_id for item in candidates if item.memory.memory_id not in admitted
        ],
        **({"degraded_reason": degraded_reason} if degraded_reason else {}),
    }
    tasks.record_event(
        database,
        task.task_id,
        trace_id=trace_id,
        event_type="memory_retrieval_completed",
        payload=payload,
    )

    rendered = retrieval.context_contents(database, [item.memory for item in found])
    items = [
        ContextItem(
            "retrieved_memory",
            item.memory.memory_id,
            rendered[item.memory.memory_id],
        )
        for item in found
    ]
    if degraded_reason is None:
        # A degraded result is never reused: freezing one judge timeout would
        # cost the task its memory for every remaining iteration.
        _remember(task.task_id, fingerprint, items, payload)
    return list(items)
