"""Idle-gated single-worker loop for background enrichment jobs."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

from harness.config import (
    ArtifactMemorySettings,
    CodeSettings,
    ContextSettings,
    IngestSettings,
    InitiativeSettings,
    LifecycleSettings,
    MemorySettings,
    ReflectionSettings,
    ScheduleSettings,
    WorkingMemorySettings,
)
from harness.diagnostics import describe_error, get_logger
from harness.ids import new_id
from harness.jobs import handlers
from harness.llm.client import LLMProvider
from harness.store import events, jobs, tasks
from harness.store.db import Database, transaction
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry

_log = get_logger("worker")

# A crashing loop backs off instead of spinning: the failure is usually a lock
# or a disk condition that needs time, not another immediate attempt.
MIN_BACKOFF_S = 1.0
MAX_BACKOFF_S = 60.0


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

    def can_run_p1(self) -> bool:
        return self._active_chats == 0

    @contextmanager
    def yielded_to_background(self) -> Iterator[None]:
        """Release the interactive gate while a turn is blocked on P1 work.

        The gate keeps background work from competing with an interactive turn
        for the one model. A turn waiting on a task it just started is not
        competing with that task, it is blocked on it — and because `/chat`
        counts as active for its whole life, a turn that waited without
        yielding would wait on itself forever.
        """
        self.chat_finished()
        try:
            yield
        finally:
            self.chat_started()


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
        embedding_document_prefix: str = "",
        recent_turn_budget: int | None = None,
        consolidation_trigger_sessions: int | None = None,
        core_memory_budget: int = 1500,
        large_diff_fraction: float = 0.30,
        agent_registry: ToolRegistry | None = None,
        agent_gateway: ToolGateway | None = None,
        context_settings: ContextSettings | None = None,
        agent_memory_settings: MemorySettings | None = None,
        artifact_memory_settings: ArtifactMemorySettings | None = None,
        ingest_settings: IngestSettings | None = None,
        code_settings: CodeSettings | None = None,
        working_memory_settings: WorkingMemorySettings | None = None,
        embedding_query_prefix: str = "",
        workspace=None,
        schedule_settings: ScheduleSettings | None = None,
        scheduled_budget_defaults: dict[str, int] | None = None,
        schedule_clock=None,
        lifecycle_settings: LifecycleSettings | None = None,
        reflection_settings: ReflectionSettings | None = None,
        initiative_settings: InitiativeSettings | None = None,
        maintenance_interval_s: float = 0.0,
        retry_backoff_s: float = 0.0,
    ) -> None:
        self.database = database
        self.llm = llm
        self.activity = activity
        self.idle_seconds = idle_seconds
        self.max_attempts = max_attempts
        self.embedding_dimension = embedding_dimension
        self.embedding_document_prefix = embedding_document_prefix
        self.recent_turn_budget = recent_turn_budget
        self.consolidation_trigger_sessions = consolidation_trigger_sessions
        self.core_memory_budget = core_memory_budget
        self.large_diff_fraction = large_diff_fraction
        self.agent_registry = agent_registry
        self.agent_gateway = agent_gateway
        self.context_settings = context_settings
        self.agent_memory_settings = agent_memory_settings
        self.artifact_memory_settings = artifact_memory_settings
        self.ingest_settings = ingest_settings
        self.code_settings = code_settings
        self.working_memory_settings = working_memory_settings
        self.embedding_query_prefix = embedding_query_prefix
        self.workspace = workspace
        self.schedule_settings = schedule_settings
        self.scheduled_budget_defaults = scheduled_budget_defaults
        self.schedule_clock = schedule_clock
        self.lifecycle_settings = lifecycle_settings
        self.reflection_settings = reflection_settings
        self.initiative_settings = initiative_settings
        self.maintenance_interval_s = maintenance_interval_s
        self.retry_backoff_s = retry_backoff_s
        self._last_maintenance_at: float | None = None
        # Liveness surface for /health: the loop's last completed iteration and
        # how many times it has had to recover from an unexpected failure.
        self.last_iteration_at = time.monotonic()
        self.crash_count = 0

    def job_deps(self) -> handlers.JobDeps:
        """Bundle what the enrichment handlers read.

        Rebuilt per dispatch rather than cached at construction, so a test or
        an operator that swaps something on the worker is not shadowed by a
        stale copy.
        """
        return handlers.JobDeps(
            database=self.database,
            llm=self.llm,
            registry=self.agent_registry,
            artifact_memory_settings=self.artifact_memory_settings,
            lifecycle_settings=self.lifecycle_settings,
            reflection_settings=self.reflection_settings,
            embedding_dimension=self.embedding_dimension,
            embedding_document_prefix=self.embedding_document_prefix,
            recent_turn_budget=self.recent_turn_budget,
            core_memory_budget=self.core_memory_budget,
            large_diff_fraction=self.large_diff_fraction,
            working_memory_settings=self.working_memory_settings,
        )

    def _end_task_without_a_driver(
        self, agent_job: jobs.Job, *, trace_id: str, error: Mapping[str, str] | None
    ) -> None:
        """End a task whose `agent_step` job has died.

        A dead job is never claimed again, so `run_and_reschedule` will not be
        called and nothing else advances the task. `reconcile` does not cover
        this: it acts on a live task only when the deadline has passed, and a
        job dies within seconds of a failure while the deadline is half an hour
        out. `task_a86c2e43` (2026-08-06) therefore sat in `planning` for
        2h29m — visible nowhere but the jobs CLI — until an unrelated deploy
        restarted the container and startup reconciliation expired it.

        The partial result is what makes this safe to do promptly: it reports
        every confirmed effect the task already landed, so ending early still
        owes the operator a full account of what happened.
        """
        if jobs.get(self.database, agent_job.job_id).status != "dead":
            return
        task_id = agent_job.payload.get("task_id")
        if task_id is None:
            return
        from harness.agent.execution import expire_with_partial_result
        from harness.store import graph_checkpoints

        task = tasks.get(self.database, str(task_id))
        if task.status in tasks.TERMINAL_STATUSES:
            return
        detail = (error or {}).get("error_type") or "job died"
        expire_with_partial_result(
            self.database,
            task,
            trace_id=trace_id,
            summary=f"agent step job died and will not be retried ({detail})",
        )
        graph_checkpoints.delete_thread(self.database, task.task_id)
        tasks.record_event(
            self.database,
            task.task_id,
            trace_id=trace_id,
            event_type="task_reconciled",
            payload={"decision": "expired", "cause": "agent_step_job_dead"},
        )

    def _maintenance_is_due(self) -> bool:
        """Rate-limit the maintenance scan; it is the only unbounded hot path.

        An interval of 0 restores the old every-tick behaviour, which is what
        the maintenance tests want.
        """
        if self.maintenance_interval_s <= 0:
            return True
        now = time.monotonic()
        if self._last_maintenance_at is not None and (
            now - self._last_maintenance_at < self.maintenance_interval_s
        ):
            return False
        self._last_maintenance_at = now
        return True

    async def run_once(self) -> bool:
        """Run at most one supported job; return whether a job was claimed."""
        if (
            self.activity.can_run_p1()
            and self.initiative_settings is not None
            and self.initiative_settings.enabled
        ):
            from datetime import datetime

            now = datetime.now().astimezone()
            # The end of quiet hours is the v1 daily delivery window. Timely
            # holds and digest batches share it; no class can invent another.
            if now.strftime("%H:%M") == self.initiative_settings.quiet_hours[1]:
                from harness.store.initiative import release_held

                release_held(
                    self.database,
                    settings=self.initiative_settings,
                    now=now,
                    trace_id=new_id("trace"),
                )
        if (
            self.activity.can_run_p1()
            and self.schedule_settings is not None
            and self.schedule_settings.enabled
            and self.scheduled_budget_defaults is not None
        ):
            from datetime import UTC, datetime

            from harness.schedule.fire import run_due_once

            now = self.schedule_clock() if self.schedule_clock is not None else datetime.now(UTC)
            fired = run_due_once(
                self.database,
                now=now,
                settings=self.schedule_settings,
                budget_defaults=self.scheduled_budget_defaults,
            )
            if fired is not None:
                return True
        if (
            self.activity.can_run_p1()
            and self.agent_registry is not None
            and self.agent_gateway is not None
            and self.context_settings is not None
        ):
            agent_job = jobs.claim_next(self.database, kinds={"agent_step"})
            if agent_job is not None:
                trace_id = str(agent_job.payload.get("trace_id") or new_id("trace"))
                try:
                    from harness.agent.loop import run_and_reschedule

                    await run_and_reschedule(
                        self.database,
                        self.llm,
                        self.agent_registry,
                        self.agent_gateway,
                        task_id=str(agent_job.payload["task_id"]),
                        context_settings=self.context_settings,
                        memory_settings=self.agent_memory_settings,
                        embedding_query_prefix=self.embedding_query_prefix,
                        ingest_settings=self.ingest_settings,
                        code_settings=self.code_settings,
                        working_memory_settings=self.working_memory_settings,
                        trace_id=trace_id,
                    )
                except asyncio.CancelledError:
                    jobs.release(self.database, agent_job.job_id)
                    raise
                except Exception as error:
                    jobs.fail(
                        self.database,
                        agent_job,
                        max_attempts=self.max_attempts,
                        trace_id=trace_id,
                        session_id=None,
                        error=describe_error(error),
                        retry_backoff_s=self.retry_backoff_s,
                    )
                    self._end_task_without_a_driver(
                        agent_job, trace_id=trace_id, error=describe_error(error)
                    )
                else:
                    from harness.store import schedules as schedule_store

                    schedule_store.surface_task_status(
                        self.database,
                        str(agent_job.payload["task_id"]),
                        trace_id=trace_id,
                    )
                    if self.initiative_settings is not None and self.initiative_settings.enabled:
                        from datetime import datetime

                        from harness.initiative.compose import surface_task_message

                        await surface_task_message(
                            self.database,
                            task_id=str(agent_job.payload["task_id"]),
                            settings=self.initiative_settings,
                            llm=self.llm,
                            trace_id=trace_id,
                            now=datetime.now().astimezone(),
                        )
                    jobs.complete(self.database, agent_job.job_id)
                return True

        if not self.activity.can_run_p2(self.idle_seconds):
            return False
        if (
            self.recent_turn_budget is not None
            and self.consolidation_trigger_sessions is not None
            and self._maintenance_is_due()
        ):
            # Unconfigured reflection is the disabled default, so the interval
            # is always readable and the enabled flag still gates the enqueue.
            reflection_settings = self.reflection_settings or ReflectionSettings()
            jobs.schedule_maintenance(
                self.database,
                recent_turn_budget=self.recent_turn_budget,
                consolidation_trigger_sessions=self.consolidation_trigger_sessions,
                lifecycle_enabled=(
                    self.lifecycle_settings is not None and self.lifecycle_settings.enabled
                ),
                reflection_enabled=reflection_settings.enabled,
                posture_computation_interval_s=(reflection_settings.posture_computation_interval_s),
                working_memory_enabled=(
                    self.working_memory_settings is not None
                    and self.working_memory_settings.enabled
                ),
            )
        job = jobs.claim_next(self.database, kinds=set(handlers.HANDLED_KINDS))
        if job is None:
            return False
        trace_id = str(job.payload.get("trace_id") or new_id("trace"))
        session_id_value = job.payload.get("session_id")
        session_id = str(session_id_value) if session_id_value is not None else None
        try:
            handler = handlers.HANDLERS.get(job.kind)
            if handler is None:  # pragma: no cover - claim set forbids it
                raise ValueError(f"no handler for job kind {job.kind!r}")
            await handler(self.job_deps(), job, trace_id)
        except asyncio.CancelledError:
            jobs.release(self.database, job.job_id)
            raise
        except Exception as error:
            jobs.fail(
                self.database,
                job,
                max_attempts=self.max_attempts,
                trace_id=trace_id,
                session_id=session_id,
                error=describe_error(error),
                retry_backoff_s=self.retry_backoff_s,
            )
        else:
            jobs.complete(self.database, job.job_id)
        return True

    async def run(self, *, poll_interval_s: float = 0.25) -> None:
        """Poll until cancelled, yielding between empty or gated iterations."""
        jobs.requeue_running(self.database)
        if self.workspace is not None and self.agent_registry is not None:
            from harness.agent.recover import reconcile

            reconcile(self.database, workspace=self.workspace, registry=self.agent_registry)
        if (
            self.schedule_settings is not None
            and self.schedule_settings.enabled
            and self.scheduled_budget_defaults is not None
        ):
            from datetime import UTC, datetime

            from harness.schedule.fire import recover_startup

            now = self.schedule_clock() if self.schedule_clock is not None else datetime.now(UTC)
            recover_startup(
                self.database,
                now=now,
                settings=self.schedule_settings,
                budget_defaults=self.scheduled_budget_defaults,
            )
        backoff = 0.0
        while True:
            try:
                handled = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                # run_once already handles per-job failures; reaching here means
                # the loop machinery itself failed (a claim, a maintenance scan,
                # a scheduled fire). Before this the loop simply ended and every
                # background function stopped until the next container restart.
                self.crash_count += 1
                self._record_iteration_failure(error)
                backoff = min(max(backoff * 2, MIN_BACKOFF_S), MAX_BACKOFF_S)
                await asyncio.sleep(backoff)
                continue
            backoff = 0.0
            self.last_iteration_at = time.monotonic()
            if not handled:
                await asyncio.sleep(poll_interval_s)
            else:
                # Give newly queued interactive requests a chance to mark the
                # activity gate before another P2 job can be claimed.
                await asyncio.sleep(0)

    def _record_iteration_failure(self, error: Exception) -> None:
        """Log the crash, then try to record it durably — in that order.

        The database is a plausible cause of the crash, so stderr comes first
        and the event append is best-effort.
        """
        fields = describe_error(error)
        _log.warning(
            "worker iteration failed (%s): %s [crash_count=%d]",
            fields["error_type"],
            fields["error_detail"],
            self.crash_count,
        )
        try:
            with transaction(self.database) as connection:
                events.append(
                    connection,
                    trace_id=new_id("trace"),
                    event_type="worker_iteration_failed",
                    payload={**fields, "crash_count": self.crash_count},
                )
        except Exception as append_error:  # pragma: no cover - defensive
            _log.error(
                "could not record worker_iteration_failed: %s",
                describe_error(append_error)["error_detail"],
            )
