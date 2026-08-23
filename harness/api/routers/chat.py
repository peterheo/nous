"""HTTP surface over the synchronous chat turn in `harness/chat/`."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from harness.api.dependencies import require_operator_context
from harness.api.models import ChatRequest, ChatResponse
from harness.api.services import Services
from harness.chat.deps import TurnDeps
from harness.chat.stream import Emit, noop_emit, stream_turn
from harness.chat.turn import run_turn
from harness.ids import new_id
from harness.store import sessions
from harness.store.db import Database


def _load_session(
    database: Database, request: ChatRequest, *, trace_id: str
) -> tuple[sessions.Session, list[Any]]:
    if request.session_id is None:
        created = sessions.create(database, partition=request.partition or "personal")
        return sessions.load_with_turns(database, created.session_id)
    session, turns = sessions.load_with_turns(database, request.session_id)
    if request.partition is not None and request.partition != session.partition:
        session = sessions.set_partition(
            database, session.session_id, request.partition, trace_id=trace_id
        )
    return session, turns


def _turn_deps(services: Services) -> TurnDeps:
    return TurnDeps(
        database=services.database,
        settings=services.settings,
        llm=services.llm,
        registry=services.registry,
        gateway=services.gateway,
        activity=services.activity,
    )


def build_router(services: Services) -> APIRouter:
    database = services.database
    router = APIRouter()
    deps = _turn_deps(services)

    @router.post("/chat", response_model=ChatResponse)
    async def chat(request: ChatRequest, http_request: Request):
        """One turn, delivered as a body or as frames on the same response.

        Content negotiation rather than a second route: §5.1's scope table
        classes routes, so a `/chat/stream` would be a new row in it, a new
        entry in `COMPANION_ROUTES`, and a new thing for the deny-by-default
        classing test to prove. The companion token already reaches
        `("POST", "/chat")` and that is unchanged.

        There is one pipeline and one commit site. `run_turn` below is the
        whole of it; the two paths differ only in how its terminal is
        delivered, which is what keeps the streamed and unstreamed turn from
        drifting apart.
        """
        trace_id = new_id("trace")
        if request.partition is not None:
            require_operator_context(http_request)
        wants_stream = "text/event-stream" in http_request.headers.get("accept", "")
        session, turns = _load_session(database, request, trace_id=trace_id)

        async def run(emit: Emit) -> tuple[str, dict[str, Any]]:
            # `accepted` first, and it carries the session id: on turn 1 the
            # client otherwise has nothing to correlate against until the turn
            # ends (`session_id` is null in the request).
            emit("accepted", {"session_id": session.session_id, "trace_id": trace_id})
            return await run_turn(
                deps,
                request,
                session=session,
                turns=turns,
                trace_id=trace_id,
                emit=emit,
            )

        if wants_stream:
            return StreamingResponse(
                stream_turn(run, trace_id=trace_id),
                media_type="text/event-stream",
                # The turn is long and deliberately silent; nothing between
                # here and the client may buffer it into a single write.
                headers={"cache-control": "no-store", "x-accel-buffering": "no"},
            )
        event, payload = await run(noop_emit)
        if event == "turn":
            return ChatResponse(**payload)
        return JSONResponse(
            status_code=payload["status"],
            content={key: value for key, value in payload.items() if key != "status"},
        )

    return router
