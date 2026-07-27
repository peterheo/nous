"""Each background job kind dispatches through its own handler.

The worker loop owns claim/complete/fail; these exercise the handlers directly,
so a kind can be pinned without standing up a poll loop. What matters here is
that the map covers exactly what the worker claims, that every handler reads its
dependencies from the bundle, and that a misconfigured dependency fails loudly
rather than silently doing nothing.
"""

from __future__ import annotations

import pytest

from harness.config import ArtifactMemorySettings, LifecycleSettings
from harness.ids import new_id
from harness.jobs import handlers
from harness.jobs.worker import ActivityTracker, Worker
from harness.llm.fake import FakeLLM
from harness.store import jobs, memories


def _job(kind: str, payload: dict | None = None) -> jobs.Job:
    return jobs.Job(
        job_id=new_id("job"),
        kind=kind,
        payload=payload or {},
        priority=2,
        status="running",
        attempts=1,
        run_after=None,
        created_at="2026-07-26T00:00:00Z",
        updated_at="2026-07-26T00:00:00Z",
    )


def _deps(database, **overrides) -> handlers.JobDeps:
    base = dict(
        database=database,
        llm=FakeLLM(dimension=8),
        registry=None,
        artifact_memory_settings=None,
        lifecycle_settings=None,
        embedding_dimension=8,
        embedding_document_prefix="",
        recent_turn_budget=None,
        core_memory_budget=1500,
        large_diff_fraction=0.30,
    )
    return handlers.JobDeps(**{**base, **overrides})


def test_the_worker_claims_exactly_what_the_map_dispatches():
    """A kind added to one side and not the other is the failure mode here."""
    assert handlers.HANDLED_KINDS == frozenset(handlers.HANDLERS)
    assert handlers.HANDLED_KINDS == {
        "distill_action",
        "distill_answer",
        "extract",
        "embed",
        "summarize",
        "consolidate",
        "lifecycle_sweep",
    }


def test_the_worker_bundles_its_own_dependencies(database):
    worker = Worker(
        database,
        FakeLLM(dimension=8),
        activity=ActivityTracker(),
        idle_seconds=0,
        max_attempts=2,
        embedding_dimension=8,
        embedding_document_prefix="passage: ",
        recent_turn_budget=100,
        core_memory_budget=900,
    )

    deps = worker.job_deps()

    assert deps.database is database
    assert deps.llm is worker.llm
    assert deps.embedding_document_prefix == "passage: "
    assert deps.recent_turn_budget == 100
    assert deps.core_memory_budget == 900


def test_the_bundle_is_rebuilt_so_a_swapped_dependency_is_seen(database):
    worker = Worker(
        database,
        FakeLLM(dimension=8),
        activity=ActivityTracker(),
        idle_seconds=0,
        max_attempts=2,
    )
    replacement = FakeLLM(dimension=8)

    worker.llm = replacement

    assert worker.job_deps().llm is replacement


async def test_embed_writes_the_prefixed_embedding(database):
    memory = memories.write_candidate(
        database,
        subject_key="employer",
        value="Capital One",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="My employer is Capital One.",
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
    ).memory
    embedded: list[str] = []

    class RecordingLLM(FakeLLM):
        async def embed(self, text: str) -> list[float]:
            embedded.append(text)
            return await super().embed(text)

    deps = _deps(database, llm=RecordingLLM(dimension=8), embedding_document_prefix="passage: ")

    await handlers.handle_embed(deps, _job("embed", {"memory_id": memory.memory_id}), "trace_1")

    assert embedded == ["passage: Capital One"]
    assert memories.has_embedding(database, memory.memory_id) is True


async def test_lifecycle_sweep_is_a_no_op_while_the_lifecycle_is_disabled(database, monkeypatch):
    """A sweep queued before the operator turned the lifecycle off must not run."""
    from harness.memory import lifecycle

    swept: list[str] = []
    monkeypatch.setattr(lifecycle, "sweep", lambda _db, *, trace_id: swept.append(trace_id))
    job = _job("lifecycle_sweep")

    await handlers.handle_lifecycle_sweep(
        _deps(database, lifecycle_settings=LifecycleSettings(enabled=False)), job, "trace_1"
    )
    assert swept == []

    await handlers.handle_lifecycle_sweep(
        _deps(database, lifecycle_settings=LifecycleSettings(enabled=True)), job, "trace_1"
    )
    assert swept == ["trace_1"]


async def test_summarize_without_a_turn_budget_refuses(database):
    with pytest.raises(ValueError, match="recent-turn budget"):
        await handlers.handle_summarize(
            _deps(database),
            _job("summarize", {"session_id": "ses_1"}),
            "trace_1",
        )


async def test_distill_action_without_artifact_settings_refuses(database):
    with pytest.raises(ValueError, match="artifact memory worker is not configured"):
        await handlers.handle_distill_action(
            _deps(database),
            _job("distill_action", {"action_id": "act_1", "source_event_id": "evt_1"}),
            "trace_1",
        )


async def test_distill_answer_without_artifact_settings_refuses(database):
    with pytest.raises(ValueError, match="artifact memory worker is not configured"):
        await handlers.handle_distill_answer(
            _deps(database),
            _job("distill_answer", {"task_id": "task_1", "source_event_id": "evt_1"}),
            "trace_1",
        )


async def test_distill_action_needs_a_registry_even_with_settings(database):
    """The registry carries the eligible-artifact allowlist; without it, refuse."""
    deps = _deps(database, artifact_memory_settings=ArtifactMemorySettings(enabled=True))

    with pytest.raises(ValueError, match="artifact memory worker is not configured"):
        await handlers.handle_distill_action(
            deps,
            _job("distill_action", {"action_id": "act_1", "source_event_id": "evt_1"}),
            "trace_1",
        )


async def test_extract_reaches_the_extraction_path(database, monkeypatch):
    seen: dict = {}

    async def extract_job(db_, llm, *, payload, trace_id, lifecycle):
        seen.update(payload=payload, trace_id=trace_id, lifecycle=lifecycle)

    monkeypatch.setattr(handlers, "extract_job", extract_job)
    lifecycle = LifecycleSettings(enabled=False)
    deps = _deps(database, lifecycle_settings=lifecycle)

    await handlers.handle_extract(deps, _job("extract", {"session_id": "ses_1"}), "trace_1")

    assert seen == {
        "payload": {"session_id": "ses_1"},
        "trace_id": "trace_1",
        "lifecycle": lifecycle,
    }


async def test_consolidate_rebuilds_one_partition_while_the_lifecycle_is_off(database, monkeypatch):
    """Phase 8 §6.4: partitioned core blocks only once the lifecycle is enabled."""
    partitions: list[str] = []

    async def run(db_, llm, **kwargs):
        partitions.append(kwargs["partition"])

    monkeypatch.setattr(handlers.consolidate, "run", run)

    await handlers.handle_consolidate(_deps(database), _job("consolidate"), "trace_1")
    assert partitions == ["personal"]

    partitions.clear()
    await handlers.handle_consolidate(
        _deps(database, lifecycle_settings=LifecycleSettings(enabled=True)),
        _job("consolidate"),
        "trace_1",
    )
    assert partitions == list(memories.PARTITIONS)
