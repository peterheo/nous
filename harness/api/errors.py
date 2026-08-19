"""The store exceptions that always mean the same HTTP answer.

A route that calls the store owes the caller a status for each way the call can
fail. Most of those answers are route-specific — the same `ValueError` is a 409
in one place and a 422 in another, and a bare `LookupError` carries a different
"not found" noun at each of its twelve sites — so those mappings stay written
out at the call site where the context is.

The exceptions below are the ones with no such ambiguity: each names exactly
one missing or conflicting thing, and every route that catches it answers
identically. Registering them once means a route that forgets to catch one
returns its proper status instead of a 500, which is the actual failure this
prevents; the repeated try/except blocks going away is the smaller half.

Deliberately not registered: `LookupError` and `ValueError` themselves. Both
are raised by the standard library, so a global handler for either would turn
an unrelated `KeyError` or a bad `int()` deep in a request into a plausible
404 or 422 and hide the bug.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from harness.store import ingest as ingest_store
from harness.store import mcp as mcp_store
from harness.store import memories, sessions, tasks
from harness.store import schedules as schedule_store
from harness.tools import vcs

__all__ = ["STATUS_BY_EXCEPTION", "install_error_handlers"]

# `None` as the detail means "use str(exception)", for the errors whose message
# is written to be read by the operator.
STATUS_BY_EXCEPTION: dict[type[Exception], tuple[int, str | None]] = {
    memories.MemoryNotFound: (404, "memory not found"),
    tasks.TaskNotFound: (404, "task not found"),
    tasks.IllegalTransition: (409, None),
    sessions.SessionNotFound: (404, "unknown session"),
    schedule_store.ScheduleNotFound: (404, "schedule not found"),
    schedule_store.TemplateNotFound: (404, "template not found"),
    schedule_store.TemplateHasLiveSchedules: (409, "template has live schedules"),
    mcp_store.MCPServerNotFound: (404, "MCP server not found"),
    ingest_store.IngestSourceNotFound: (404, "ingest source not found"),
    vcs.GitUnavailable: (409, None),
}


def install_error_handlers(app: FastAPI) -> None:
    """Register one handler per unambiguous store exception.

    A route that catches one of these itself still wins: FastAPI only reaches
    an application handler for an exception that left the route uncaught. That
    is what keeps the two sites which deliberately answer with a combined
    message — `task or action not found` — saying what they say.
    """
    for exception, (status_code, detail) in STATUS_BY_EXCEPTION.items():
        app.add_exception_handler(exception, _handler(status_code, detail))


def _handler(status_code: int, detail: str | None):
    async def handle(_request: Request, exception: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status_code,
            content={"detail": detail if detail is not None else str(exception)},
        )

    return handle
