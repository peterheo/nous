"""SSE transport for the synchronous chat turn."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

from harness.diagnostics import describe_error, get_logger
from harness.store import tasks
from harness.store.db import Database

_log = get_logger("chat")

# A comment line every 15 s so an intermediary sees bytes on a response that is
# deliberately silent for most of a minute. Measured on the path the phone uses
# — `tailscale serve` proxying `…ts.net/nous` — which tolerated 51.5 s of total
# silence and answered 200, so this is conservative for *this* deployment and
# exists for the networks it is not measured on.
_HEARTBEAT_S = 15.0

# The two frames that may end a stream. Named rather than inlined because
# "exactly one of these, in last position" is the rule every client's error
# handling is written against.
_TERMINAL_EVENTS = frozenset({"turn", "error"})

Emit = Callable[[str, dict[str, Any]], None]


def noop_emit(event: str, payload: dict[str, Any]) -> None:
    """The JSON path's emitter. One pipeline, one commit site, no second copy."""


def _frame(event: str, payload: dict[str, Any]) -> str:
    """One SSE frame. `json.dumps` escapes newlines, so a payload cannot forge
    a frame boundary out of its own content."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return f"event: {event}\ndata: {body}\n\n"


async def stream_turn(
    run_turn: Callable[[Emit], Awaitable[tuple[str, dict[str, Any]]]],
    *,
    trace_id: str,
) -> Any:
    """Frames from one turn, terminal last, on the response it already owed.

    The pipeline runs as a task and pushes progress into a queue; the terminal
    it returns is pushed on the same queue so ordering is a property of the
    queue rather than of a race between "is it done" and "is the queue empty".

    An unexpected exception becomes a terminal `error` frame rather than a
    truncated stream, because a stream that simply stops is indistinguishable
    from a dropped connection — and the two have different remedies.
    """
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    async def drive() -> None:
        try:
            terminal = await run_turn(lambda event, payload: queue.put_nowait((event, payload)))
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - the frame is the report
            fields = describe_error(error)
            _log.error(
                "streamed turn failed for trace %s (%s): %s",
                trace_id,
                fields["error_type"],
                fields["error_detail"],
            )
            terminal = ("error", {"detail": "storage failure", "status": 500, "trace_id": trace_id})
        queue.put_nowait(terminal)
        queue.put_nowait(None)

    runner = asyncio.create_task(drive())
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=_HEARTBEAT_S)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if item is None:
                return
            yield _frame(*item)
    finally:
        # A client that walked away cancels the generator; the turn it started
        # is cancelled with it rather than left running against a dead socket.
        if not runner.done():
            runner.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await runner


def _task_progress(database: Database, task: Any) -> dict[str, Any]:
    """Project a task row into a progress frame.

    Identifiers, durable status, the plan step, and the registry tool id — the
    §9 list, and nothing outside it. The goal is the user's own message
    verbatim (the 2026-08-09 no-goal-field rule), so it discloses nothing the
    client did not send. Every field here is already readable by a companion
    token through `GET /task/{id}`; this is a push of existing state, not a new
    window onto it.
    """
    payload: dict[str, Any] = {"task_id": task.task_id, "status": task.status}
    steps = tasks.get_steps(database, task.plan_id) if task.plan_id else []
    active = next((step for step in steps if step.status == "active"), None)
    if active is not None:
        payload["step"] = {
            "seq": active.seq,
            "of": len(steps),
            "description": active.description,
        }
    if task.pending_action_id:
        with suppress(Exception):
            payload["tool_id"] = tasks.get_action(database, task.pending_action_id).tool_id
    return payload
