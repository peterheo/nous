"""Idle-gated single-worker loop for background enrichment jobs."""

from __future__ import annotations

import asyncio
import time

from harness.ids import new_id
from harness.llm.client import LLMProvider
from harness.memory.extraction import extract_turn
from harness.store import jobs, memories
from harness.store.db import Database


class ActivityTracker:
    """Track interactive activity using the event loop's monotonic clock."""

    def __init__(self) -> None:
        self._active_chats = 0
        self._last_chat_finished = time.monotonic()

    def chat_started(self) -> None:
        self._active_chats += 1

    def chat_finished(self) -> None:
        self._active_chats = max(0, self._active_chats - 1)
        self._last_chat_finished = time.monotonic()

    def can_run_p2(self, idle_seconds: float) -> bool:
        return self._active_chats == 0 and (
            time.monotonic() - self._last_chat_finished >= idle_seconds
        )


class Worker:
    def __init__(
        self,
        database: Database,
        llm: LLMProvider,
        *,
        activity: ActivityTracker,
        idle_seconds: float,
        max_attempts: int,
        embedding_dimension: int = 768,
    ) -> None:
        self.database = database
        self.llm = llm
        self.activity = activity
        self.idle_seconds = idle_seconds
        self.max_attempts = max_attempts
        self.embedding_dimension = embedding_dimension

    async def run_once(self) -> bool:
        """Run at most one supported job; return whether a job was claimed."""
        if not self.activity.can_run_p2(self.idle_seconds):
            return False
        job = jobs.claim_next(self.database, kinds={"extract", "embed"})
        if job is None:
            return False
        trace_id = str(job.payload.get("trace_id") or new_id("trace"))
        session_id_value = job.payload.get("session_id")
        session_id = str(session_id_value) if session_id_value is not None else None
        try:
            if job.kind == "extract":
                if session_id is None:
                    raise ValueError("extract job has no session_id")
                await extract_turn(
                    self.database,
                    self.llm,
                    user_turn_id=str(job.payload["user_turn_id"]),
                    assistant_turn_id=str(job.payload["assistant_turn_id"]),
                    trace_id=trace_id,
                    session_id=session_id,
                    source_event_id=(
                        str(job.payload["source_event_id"])
                        if job.payload.get("source_event_id") is not None
                        else None
                    ),
                )
            else:
                memory_id = str(job.payload["memory_id"])
                memory = memories.get(self.database, memory_id)
                embedding = await self.llm.embed(memory.value)
                memories.write_embedding(
                    self.database,
                    memory_id,
                    embedding,
                    dimension=self.embedding_dimension,
                )
        except asyncio.CancelledError:
            jobs.release(self.database, job.job_id)
            raise
        except Exception:
            jobs.fail(
                self.database,
                job,
                max_attempts=self.max_attempts,
                trace_id=trace_id,
                session_id=session_id,
            )
        else:
            jobs.complete(self.database, job.job_id)
        return True

    async def run(self, *, poll_interval_s: float = 0.25) -> None:
        """Poll until cancelled, yielding between empty or gated iterations."""
        jobs.requeue_running(self.database)
        while True:
            handled = await self.run_once()
            if not handled:
                await asyncio.sleep(poll_interval_s)
            else:
                # Give newly queued interactive requests a chance to mark the
                # activity gate before another P2 job can be claimed.
                await asyncio.sleep(0)
