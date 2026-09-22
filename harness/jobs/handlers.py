"""Handlers for the background enrichment job kinds the worker claims.

Each kind is a small coroutine over one typed dependency bundle rather than a
branch in the worker loop, so a kind can be exercised without standing up a
worker, and adding one cannot silently widen what the loop claims: the claim
set in :data:`HANDLED_KINDS` is derived from the map itself.

The bundle carries only what the handlers read. Claim, complete, fail, and
release stay in the worker, because they are loop concerns and their ordering
is what the resiliency tests pin.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import MappingProxyType

from harness.config import (
    ArtifactMemorySettings,
    LifecycleSettings,
    ReflectionSettings,
    WorkingMemorySettings,
)
from harness.ids import utc_now
from harness.llm.client import LLMProvider
from harness.memory import consolidate, summarize
from harness.memory.extraction import extract_job
from harness.store import jobs, memories
from harness.store.db import Database
from harness.tools.registry import ToolRegistry

__all__ = ["HANDLED_KINDS", "HANDLERS", "JobDeps", "JobHandler"]


@dataclass(frozen=True, slots=True)
class JobDeps:
    """What the enrichment handlers need, without the worker's loop state.

    Built per iteration from the worker's own attributes, so a test that
    replaces something on the worker still reaches the handlers.
    """

    database: Database
    llm: LLMProvider
    registry: ToolRegistry | None
    artifact_memory_settings: ArtifactMemorySettings | None
    lifecycle_settings: LifecycleSettings | None
    reflection_settings: ReflectionSettings | None
    embedding_dimension: int
    embedding_document_prefix: str
    recent_turn_budget: int | None
    core_memory_budget: int
    large_diff_fraction: float
    working_memory_settings: WorkingMemorySettings | None = None

    @property
    def lifecycle_enabled(self) -> bool:
        return self.lifecycle_settings is not None and self.lifecycle_settings.enabled

    @property
    def reflection_enabled(self) -> bool:
        return self.reflection_settings is not None and self.reflection_settings.enabled

    @property
    def working_memory_enabled(self) -> bool:
        return self.working_memory_settings is not None and self.working_memory_settings.enabled


JobHandler = Callable[[JobDeps, jobs.Job, str], Awaitable[None]]


async def handle_distill_action(deps: JobDeps, job: jobs.Job, trace_id: str) -> None:
    if deps.registry is None or deps.artifact_memory_settings is None:
        raise ValueError("artifact memory worker is not configured")
    from harness.memory.artifacts import distill_action

    distill_action(
        deps.database,
        deps.registry,
        settings=deps.artifact_memory_settings,
        action_id=str(job.payload["action_id"]),
        source_event_id=str(job.payload["source_event_id"]),
        trace_id=trace_id,
    )


async def handle_distill_answer(deps: JobDeps, job: jobs.Job, trace_id: str) -> None:
    if deps.artifact_memory_settings is None:
        raise ValueError("artifact memory worker is not configured")
    from harness.memory.answers import distill_answer

    await distill_answer(
        deps.database,
        deps.llm,
        settings=deps.artifact_memory_settings,
        task_id=str(job.payload["task_id"]),
        source_event_id=str(job.payload["source_event_id"]),
        trace_id=trace_id,
    )


async def handle_extract(deps: JobDeps, job: jobs.Job, trace_id: str) -> None:
    await extract_job(
        deps.database,
        deps.llm,
        payload=job.payload,
        trace_id=trace_id,
        lifecycle=deps.lifecycle_settings,
    )


async def handle_lifecycle_sweep(deps: JobDeps, job: jobs.Job, trace_id: str) -> None:
    # A leftover queued sweep after the operator disables the lifecycle
    # completes as a no-op: no transitions while off.
    if not deps.lifecycle_enabled:
        return
    from harness.memory.lifecycle import sweep

    sweep(deps.database, trace_id=trace_id)


async def handle_posture_computation(deps: JobDeps, job: jobs.Job, trace_id: str) -> None:
    # A leftover queued computation after the operator disables reflection
    # completes as a no-op, like the lifecycle sweep above.
    if not deps.reflection_enabled:
        return
    assert deps.reflection_settings is not None  # reflection_enabled implies it
    from harness.reflection.posture import compute_posture

    # The `posture_computed` event is the whole notification path for now: a
    # governance_digest needs a task and action context (Phase 11), so the
    # operator reads crossings through `python -m harness.cli.reflection list`.
    compute_posture(deps.database, settings=deps.reflection_settings, trace_id=trace_id)


async def handle_embed(deps: JobDeps, job: jobs.Job, trace_id: str) -> None:
    memory_id = str(job.payload["memory_id"])
    memory = memories.get(deps.database, memory_id)
    embedding = await deps.llm.embed(f"{deps.embedding_document_prefix}{memory.value}")
    memories.write_embedding(
        deps.database,
        memory_id,
        embedding,
        dimension=deps.embedding_dimension,
    )


async def handle_summarize(deps: JobDeps, job: jobs.Job, trace_id: str) -> None:
    if deps.recent_turn_budget is None:
        raise ValueError("summarize worker has no recent-turn budget")
    await summarize.run(
        deps.database,
        deps.llm,
        session_id=str(job.payload["session_id"]),
        recent_budget=deps.recent_turn_budget,
        trace_id=trace_id,
    )


async def handle_consolidate(deps: JobDeps, job: jobs.Job, trace_id: str) -> None:
    # Core blocks are partitioned like the memories they summarize (Phase 8
    # §6.4). With the lifecycle disabled only the default partition exists, so
    # this is one rebuild exactly as before.
    partitions = memories.PARTITIONS if deps.lifecycle_enabled else ("personal",)
    for partition in partitions:
        await consolidate.run(
            deps.database,
            deps.llm,
            token_budget=deps.core_memory_budget,
            large_diff_fraction=deps.large_diff_fraction,
            trace_id=trace_id,
            lifecycle=deps.lifecycle_settings,
            partition=partition,
        )


async def handle_working_memory_sweep(deps: JobDeps, job: jobs.Job, trace_id: str) -> None:
    # A leftover queued sweep after the operator disables working memory
    # completes as a no-op, like the lifecycle sweep above.
    if not deps.working_memory_enabled:
        return
    assert deps.working_memory_settings is not None  # working_memory_enabled implies it
    from datetime import datetime, timedelta

    from harness.store import working_memory

    cutoff = (
        datetime.fromisoformat(utc_now())
        - timedelta(days=deps.working_memory_settings.retention_days)
    ).isoformat()
    working_memory.delete_older_than(deps.database, cutoff=cutoff)


async def handle_embed_working_memory(deps: JobDeps, job: jobs.Job, trace_id: str) -> None:
    from harness.store import working_memory

    entry_id = str(job.payload["entry_id"])
    entry = working_memory.get(deps.database, entry_id)
    embedding = await deps.llm.embed(f"{deps.embedding_document_prefix}{entry.content}")
    working_memory.write_embedding(
        deps.database,
        entry_id,
        embedding,
        dimension=deps.embedding_dimension,
    )


HANDLERS: MappingProxyType[str, JobHandler] = MappingProxyType(
    {
        "distill_action": handle_distill_action,
        "distill_answer": handle_distill_answer,
        "extract": handle_extract,
        "lifecycle_sweep": handle_lifecycle_sweep,
        "posture_computation": handle_posture_computation,
        "embed": handle_embed,
        "summarize": handle_summarize,
        "consolidate": handle_consolidate,
        "working_memory_sweep": handle_working_memory_sweep,
        "embed_working_memory": handle_embed_working_memory,
    }
)

# The worker claims exactly what it can dispatch.
HANDLED_KINDS: frozenset[str] = frozenset(HANDLERS)
