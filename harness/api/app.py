"""FastAPI application composition for the chat and background enrichment runtime.

This module owns wiring only: it builds the runtime services, defines the
application lifecycle, and mounts the routers in ``harness/api/routers/``. Route
behaviour lives in those modules, not here.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import Depends, FastAPI, Request

from harness.api.dependencies import bearer_dependency
from harness.api.errors import install_error_handlers
from harness.api.routers import chat as chat_router
from harness.api.routers import code as code_router
from harness.api.routers import feedback as feedback_router
from harness.api.routers import grants as grants_router
from harness.api.routers import health as health_router
from harness.api.routers import ingest as ingest_router
from harness.api.routers import initiative as initiative_router
from harness.api.routers import mcp as mcp_router
from harness.api.routers import memory as memory_router
from harness.api.routers import operator as operator_router
from harness.api.routers import overview as overview_router
from harness.api.routers import schedules as schedules_router
from harness.api.routers import sessions as sessions_router
from harness.api.routers import tasks as tasks_router
from harness.api.routers import voice as voice_router
from harness.api.services import Services, build_services

# Re-exported: these are the chat and health contracts callers already import
# from this module, and the split must not move them out from under anyone.
from harness.chat.control import generate_response
from harness.chat.prompts import (
    CONTROL_SCHEMA,
    CONTROL_SCHEMA_NAME,
    JUDGE_DEADLINE_S,
    NO_TOOLS_CLAUSE,
    SYSTEM_PROMPT,
    TOOLS_OFFERED_CLAUSE,
)
from harness.config import Settings, load
from harness.diagnostics import describe_error, get_logger
from harness.llm.client import LLMClient, LLMProvider
from harness.mcp.manager import MCPManager
from harness.store.db import Database, initialize

__all__ = [
    "CONTROL_SCHEMA",
    "CONTROL_SCHEMA_NAME",
    "JUDGE_DEADLINE_S",
    "NO_TOOLS_CLAUSE",
    "SYSTEM_PROMPT",
    "TOOLS_OFFERED_CLAUSE",
    "app",
    "create_app",
    "generate_response",
    "initialize",
]

_log = get_logger("api")

# Watchdog bounds for the background worker task (see ``supervise_worker``).
WORKER_RESTART_DELAY_S = 5.0
WORKER_MAX_RESTARTS_PER_HOUR = 12

# Mounted in this order so route matching stays exactly as it was before the
# split. Every path is distinct, but the order is part of the contract.
_ROUTER_MODULES = (
    health_router,
    mcp_router,
    schedules_router,
    ingest_router,
    tasks_router,
    memory_router,
    operator_router,
    overview_router,
    grants_router,
    initiative_router,
    chat_router,
    sessions_router,
    voice_router,
    feedback_router,
    code_router,
)


async def supervise_worker(services: Services) -> None:
    """Keep the worker loop running, and make a hard-broken loop visible.

    ``Worker.run`` now survives its own iteration failures, so reaching the
    end of it means the recovery path itself broke. Restart it, but bounded:
    a loop that cannot stay up becomes a loud, slow restart cycle rather
    than a hot one or a silent stop.
    """
    restarts: list[float] = []
    while True:
        try:
            await services.worker.run()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            fields = describe_error(error)
            _log.error(
                "worker loop raised out of its recovery path (%s): %s",
                fields["error_type"],
                fields["error_detail"],
            )
        else:
            _log.error("worker loop ended unexpectedly")
        now = time.monotonic()
        restarts = [at for at in restarts if now - at < 3600.0]
        if len(restarts) >= WORKER_MAX_RESTARTS_PER_HOUR:
            _log.critical(
                "worker restarted %d times in the last hour; giving up until "
                "the process is restarted",
                len(restarts),
            )
            return
        restarts.append(now)
        await asyncio.sleep(WORKER_RESTART_DELAY_S)


def _build_lifespan(services: Services):
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if services.settings.mcp.enabled:
            await mcp_router.connect_enabled_servers(services)
        task = asyncio.create_task(supervise_worker(services))
        app.state.worker_task = task
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            await services.mcp_manager.shutdown()
            # The long-lived HTTP clients outlive individual requests, so the
            # lifespan is what closes their pools.
            for closable in (services.llm, services.gateway.egress, services.voice):
                aclose = getattr(closable, "aclose", None)
                if aclose is not None:
                    await aclose()

    return lifespan


def create_app(
    *,
    settings: Settings,
    database: Database,
    llm: LLMProvider,
    mcp_manager: MCPManager | None = None,
    voice_transport=None,
) -> FastAPI:
    services = build_services(
        settings=settings,
        database=database,
        llm=llm,
        mcp_manager=mcp_manager,
        voice_transport=voice_transport,
    )

    app = FastAPI(
        title="harness",
        dependencies=[Depends(bearer_dependency(settings))],
        lifespan=_build_lifespan(services),
        # FastAPI mounts /openapi.json, /docs, and /redoc as plain Starlette
        # routes, outside the dependency chain above — they answered every
        # caller unauthenticated. A schema listing every management route is
        # exactly what companion classing withholds, and nothing here consumes
        # it, so the surface is removed rather than guarded.
        openapi_url=None,
    )
    app.state.services = services
    app.state.activity = services.activity
    app.state.worker = services.worker
    app.state.mcp_manager = services.mcp_manager

    @app.middleware("http")
    async def track_chat_activity(request: Request, call_next):
        """Hold the idle gate for the whole life of a chat turn.

        `call_next` returns when the response *starts*, which for a streamed
        turn is before a single byte of the body generator has run. Ending the
        accounting there would mark every streamed turn inactive for its entire
        life, and `can_run_p1`/`can_run_p2` (`jobs/worker.py`) would let
        background work run against a live interactive turn — the hazard
        `DESIGN_CHAT_PROGRESS_STREAM.md` §4.3 named. The generator is wrapped
        rather than a second accounting site added, so a turn still starts and
        finishes in exactly one place.

        `_await_task`'s deliberate `yielded_to_background()` window is
        unaffected: it releases and reclaims the gate inside this span, which
        is what lets a turn wait on the worker without waiting on itself.
        """
        if request.url.path != "/chat":
            return await call_next(request)
        services.activity.chat_started()
        finished = False

        def finish() -> None:
            nonlocal finished
            if not finished:
                finished = True
                services.activity.chat_finished()

        try:
            response = await call_next(request)
        except BaseException:
            finish()
            raise
        iterator = getattr(response, "body_iterator", None)
        if iterator is None:
            finish()
            return response

        async def spanning():
            try:
                async for chunk in iterator:
                    yield chunk
            finally:
                # A client that disconnects mid-stream closes the generator, so
                # this is also the abandoned-turn path.
                finish()

        response.body_iterator = spanning()
        return response

    install_error_handlers(app)
    for module in _ROUTER_MODULES:
        app.include_router(module.build_router(services))

    return app


_default_app: FastAPI | None = None


def _build_default_app() -> FastAPI:
    settings = load()
    database = Database("harness.db")
    initialize(database, vector_dimension=settings.embeddings.dimension)
    return create_app(
        settings=settings,
        database=database,
        llm=LLMClient(settings.llm, settings.embeddings),
    )


async def app(scope, receive, send) -> None:
    """ASGI entry point for ``uvicorn harness.api.app:app``.

    Built lazily so that importing this module (as the tests do) never reads
    config or touches the filesystem.
    """
    global _default_app
    if _default_app is None:
        _default_app = _build_default_app()
    await _default_app(scope, receive, send)
