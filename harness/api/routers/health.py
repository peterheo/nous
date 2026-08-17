"""Liveness reporting for the background worker and the job queue."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Request

from harness.api.services import Services
from harness.store import jobs as job_store
from harness.tools import sandbox

# A worker that has not completed an iteration in this long is not polling.
WORKER_STALL_SECONDS = 60.0


def build_router(services: Services) -> APIRouter:
    database = services.database
    worker = services.worker
    llm = services.llm
    settings = services.settings
    router = APIRouter()

    @router.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        """Report what is actually running, not a constant.

        Deliberately cheap and offline-safe: no probe of the generation or
        embedding server, only the timestamp of the last call the harness
        itself made. Worker death, a stalled loop and a dead-job backlog were
        all invisible to ``docker ps`` and to the operator before this.
        """
        queue = job_store.status_counts(database)
        # Not `queue["dead"]`: a dead job whose task is already terminal can
        # never be acted on, so reporting it as a degradation gives the operator
        # a light that cannot be turned off. Three such rows held this container
        # unhealthy for 159 consecutive checks, by which point the signal no
        # longer distinguished a new fault from the old ones. The raw count
        # still travels in the report — the rows exist and `jobs list` shows
        # them; they are simply not a live degradation.
        dead_actionable = job_store.dead_needing_attention(database)
        task = getattr(request.app.state, "worker_task", None)
        stalled_for = time.monotonic() - worker.last_iteration_at
        # No task means the lifespan never ran (tests constructing the app
        # directly); that is not a stalled worker.
        running = task is not None and not task.done()
        stalled = running and stalled_for > WORKER_STALL_SECONDS
        # Phase 13 §6.4.3: the capability is switched on but its containment
        # could not be created, so `run_command` is absent. That is the correct
        # behaviour and an invisible one -- the operator asked for a coding
        # capability and got two thirds of it -- so it degrades the light.
        # Almost always the three `security_opt` relaxations of §6.4.2 missing
        # from the container.
        sandbox_missing = settings.code.enabled and not sandbox.available()
        degraded = (
            dead_actionable > 0
            or sandbox_missing
            or (task is not None and (not running or stalled))
        )
        report: dict[str, Any] = {
            "status": "degraded" if degraded else "ok",
            "worker": {
                "alive": running,
                "seconds_since_last_iteration": round(stalled_for, 3),
                "crash_count": worker.crash_count,
            },
            "jobs": {
                **{key: queue[key] for key in ("queued", "running", "dead")},
                "dead_actionable": dead_actionable,
            },
        }
        if settings.code.enabled:
            report["code"] = {"sandbox": not sandbox_missing}
        last_call_at = getattr(llm, "last_call_at", None)
        if last_call_at is not None:
            report["llm"] = {"last_call_at": last_call_at, "last_call_ok": llm.last_call_ok}
        return report

    return router
