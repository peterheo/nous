"""Plan items 2.1, 2.2 and 2.5: diagnosable failures and a loop that survives."""

from __future__ import annotations

import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

from harness.diagnostics import MAX_DETAIL_CHARS, describe_error, safe_detail
from harness.jobs import handlers as handlers_module
from harness.jobs import worker as worker_module
from harness.jobs.worker import ActivityTracker, Worker
from harness.llm.fake import FakeLLM
from harness.store import events, jobs

SECRET = "Bearer sk-live-9f2b7c1d4e6a8b0c"


def _worker(database, **kwargs) -> Worker:
    return Worker(
        database,
        FakeLLM(dimension=8),
        activity=ActivityTracker(),
        idle_seconds=0,
        max_attempts=2,
        embedding_dimension=8,
        **kwargs,
    )


def _payloads(database, event_type: str) -> list[dict]:
    return [event.payload for event in events.list_events(database) if event.type == event_type]


def test_safe_detail_redacts_then_truncates() -> None:
    assert SECRET not in safe_detail(f"upstream rejected {SECRET}")
    assert "[REDACTED]" in safe_detail(f"upstream rejected {SECRET}")
    long = safe_detail("x" * (MAX_DETAIL_CHARS * 2))
    assert len(long) == MAX_DETAIL_CHARS + 1  # the ellipsis marks the cut


def test_describe_error_carries_type_and_message() -> None:
    assert describe_error(ValueError("boom")) == {
        "error_type": "ValueError",
        "error_detail": "boom",
    }


async def test_job_failure_records_why(database) -> None:
    """2.1: the event says which exception, not merely that one happened."""
    jobs.enqueue(database, kind="distill_answer", payload={"task_id": "task_1"})
    worker = _worker(database)

    assert await worker.run_once() is True

    (payload,) = _payloads(database, "job_failed")
    assert payload["kind"] == "distill_answer"
    assert payload["error_type"] == "ValueError"
    assert payload["error_detail"] == "artifact memory worker is not configured"


async def test_job_failure_detail_is_redacted(database, monkeypatch) -> None:
    jobs.enqueue(database, kind="embed", payload={"memory_id": "mem_1"})
    monkeypatch.setattr(
        handlers_module.memories,
        "get",
        lambda _database, _memory_id: SimpleNamespace(value="anything"),
    )

    async def embed(_text: str) -> list[float]:
        raise RuntimeError(f"embedding server rejected {SECRET}")

    worker = _worker(database)
    monkeypatch.setattr(worker.llm, "embed", embed)

    assert await worker.run_once() is True

    (payload,) = _payloads(database, "job_failed")
    assert payload["error_type"] == "RuntimeError"
    assert SECRET not in payload["error_detail"]
    assert "[REDACTED]" in payload["error_detail"]


def _sleep_spy(monkeypatch, *, stop_after: int) -> list[float]:
    """Replace the worker's sleeps with a recorder that cancels the loop."""
    recorded: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds: float) -> None:
        recorded.append(seconds)
        if len(recorded) >= stop_after:
            raise asyncio.CancelledError
        await real_sleep(0)

    monkeypatch.setattr(worker_module.asyncio, "sleep", fake_sleep)
    return recorded


async def test_loop_survives_a_failing_claim_and_backs_off(database, monkeypatch) -> None:
    """2.2: an exception outside run_once's per-job guard no longer ends the loop."""
    attempts = {"count": 0}

    def claim_next(_database, *, kinds):
        attempts["count"] += 1
        if attempts["count"] <= 2:
            raise sqlite3.OperationalError("database is locked")
        return None

    monkeypatch.setattr(worker_module.jobs, "claim_next", claim_next)
    sleeps = _sleep_spy(monkeypatch, stop_after=3)
    worker = _worker(database)

    with pytest.raises(asyncio.CancelledError):
        await worker.run()

    assert worker.crash_count == 2
    # Two backoffs, then the loop reached a healthy poll tick.
    assert sleeps == [1.0, 2.0, 0.25]
    failures = _payloads(database, "worker_iteration_failed")
    assert [failure["error_type"] for failure in failures] == [
        "OperationalError",
        "OperationalError",
    ]
    assert failures[0]["error_detail"] == "database is locked"
    assert [failure["crash_count"] for failure in failures] == [1, 2]


async def test_permanently_failing_loop_does_not_busy_spin(database, monkeypatch) -> None:
    def claim_next(_database, *, kinds):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(worker_module.jobs, "claim_next", claim_next)
    sleeps = _sleep_spy(monkeypatch, stop_after=9)
    worker = _worker(database)

    with pytest.raises(asyncio.CancelledError):
        await worker.run()

    assert sleeps == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0, 60.0]


async def test_healthy_iteration_advances_the_liveness_marker(database, monkeypatch) -> None:
    worker = _worker(database)
    monkeypatch.setattr(worker_module.time, "monotonic", lambda: 250.0)
    assert worker.last_iteration_at != 250.0

    _sleep_spy(monkeypatch, stop_after=1)
    with pytest.raises(asyncio.CancelledError):
        await worker.run()

    assert worker.last_iteration_at == 250.0
    assert worker.crash_count == 0
