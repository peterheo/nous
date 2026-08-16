"""Interactive chat REPL against the harness API."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Iterator

import httpx

from harness.cli.history import PromptHistory, default_history_file
from harness.config import load
from harness.store.feedback import CATEGORIES, TARGET_KINDS


class _TurnFailedError(RuntimeError):
    """The turn did not commit, or the stream ended without saying how it went."""


def _plain_turn(client: httpx.Client, payload: dict[str, object]) -> dict:
    """Return the whole committed turn, not just its prose.

    `turn_id` is what `/wrong` marks, so both this and `_streamed_turn` hand
    back the full frame. They move together on purpose: if only one carried the
    identity, flagging would work in a terminal and silently not in a pipe.
    """
    response = client.post("/chat", json=payload)
    if response.status_code != 200:
        raise _TurnFailedError(f"HTTP {response.status_code}: {response.text}")
    return response.json()


def _progress(frame: dict[str, object]) -> str:
    """One line describing what the turn is doing, from durable fields only."""
    status = str(frame.get("status", ""))
    tool = frame.get("tool_id")
    step = frame.get("step")
    if isinstance(step, dict):
        described = str(step.get("description", ""))[:56]
        line = f"step {step.get('seq')}/{step.get('of')}: {described}"
        # Without the tool, consecutive frames through one step render
        # identically and the line looks frozen while work is happening.
        return f"{line} · {tool}" if tool else line
    if tool:
        return f"{status} · {tool}"
    goal = str(frame.get("goal", ""))[:50]
    return f'started a task: "{goal}" — {status}' if goal else status


def _decoded(response: httpx.Response) -> Iterator[tuple[str, dict]]:
    """SSE lines to (event, payload) pairs. Comments and blanks are skipped,
    which is what makes the keep-alive invisible to the caller."""
    event: str | None = None
    for raw in response.iter_lines():
        if raw.startswith("event: "):
            event = raw[7:]
        elif raw.startswith("data: ") and event is not None:
            yield event, json.loads(raw[6:])
            event = None


def _streamed_turn(client: httpx.Client, payload: dict[str, object]) -> dict:
    """Read one turn as frames, narrating progress on a line that is then erased.

    The transcript that scrolls back holds only `you>` and `assistant>`, as it
    did before: progress is what the wait looks like, not what the conversation
    was. No reconnection on a drop — re-sending is the human's call, because a
    client that retried on its own could commit the turn twice.
    """
    started = time.monotonic()
    session_id = str(payload.get("session_id") or "")
    line = ""

    def paint(text: str) -> None:
        nonlocal line
        rendered = f"  {text} {time.monotonic() - started:.0f}s"
        sys.stdout.write("\r" + rendered.ljust(len(line)))
        sys.stdout.flush()
        line = rendered

    def clear() -> None:
        if line:
            sys.stdout.write("\r" + " " * len(line) + "\r")
            sys.stdout.flush()

    headers = {"accept": "text/event-stream"}
    with client.stream("POST", "/chat", json=payload, headers=headers) as response:
        if response.status_code != 200:
            response.read()
            raise _TurnFailedError(f"HTTP {response.status_code}: {response.text}")
        paint("thinking…")
        for name, frame in _decoded(response):
            if name == "accepted":
                session_id = frame["session_id"]
            elif name in {"task", "tool"}:
                paint(_progress(frame))
            elif name in {"turn", "error"}:
                clear()
                if name == "error":
                    raise _TurnFailedError(f"HTTP {frame['status']}: {frame['detail']}")
                return frame
    clear()
    # A stream that stops without a terminal frame is a failure, and the turn
    # may well have committed — so name the session rather than implying loss.
    raise _TurnFailedError(
        f"the connection dropped before the answer arrived; session {session_id or 'unknown'}"
    )


def _file_feedback(client: httpx.Client, argument: str, last_turn: dict | None) -> str:
    """Mark something wrong from inside the conversation that produced it.

    `/wrong <note>` means the answer just given. A leading `kind:id` or a bare
    category redirects it; everything after is the note. Nothing is inferred
    from the reply text — the operator says what was wrong, and the record is
    their words verbatim.
    """
    head, _, rest = argument.strip().partition(" ")
    target_kind, target_id, category, note = "turn", None, "wrong_answer", argument.strip()
    if ":" in head:
        kind, _, identifier = head.partition(":")
        if kind not in TARGET_KINDS or not identifier:
            return f"[error] target must be {'|'.join(TARGET_KINDS)} followed by ':id'"
        target_kind, target_id, note = kind, identifier, rest.strip()
        head, _, rest = note.partition(" ")
    if head in CATEGORIES:
        category, note = head, rest.strip()
    if target_id is None:
        if last_turn is None:
            return "[error] nothing said yet this session — name a target, e.g. /wrong task:tsk_1234 it booked the wrong day"
        target_id = last_turn["turn_id"]
    if not note:
        return f"[error] say what was wrong: /wrong {category} <what you would fix>"
    response = client.post(
        "/feedback",
        json={
            "target_kind": target_kind,
            "target_id": target_id,
            "category": category,
            "note": note,
            "source": "chat",
        },
    )
    if response.status_code != 200:
        return f"[error] HTTP {response.status_code}: {response.text}"
    return f"[filed] {response.json()['feedback_id']} · {category} · {target_kind}"


def _command(client: httpx.Client, message: str, last_turn: dict | None) -> str:
    """Dispatch a slash command to its one line of output."""
    command, _, argument = message.partition(" ")
    if command == "/help":
        return _help()
    if command == "/wrong":
        try:
            return _file_feedback(client, argument, last_turn)
        except httpx.HTTPError as error:
            return f"[error] {error}"
    return f"[error] unknown command {command} — /help for the list"


def _help() -> str:
    return "\n".join(
        [
            "  /wrong <note>                 mark the last answer wrong",
            f"  /wrong <category> <note>      {' | '.join(CATEGORIES)}",
            "  /wrong task:<id> <note>       mark a task, action, or session instead",
            "  /help                         this list",
            "  empty line or Ctrl-D          quit",
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with the local assistant.")
    parser.add_argument("--config", default="config.toml", help="path to config.toml")
    # BUILD_SPEC_PHASE8 §6.4: the operator's partition context for this
    # session. It rides the request envelope, never message content.
    parser.add_argument(
        "--partition",
        choices=("personal", "work"),
        help="partition context for this session (default: personal)",
    )
    args = parser.parse_args()

    settings = load(args.config)
    headers = {}
    if settings.server.bearer_token:
        headers["Authorization"] = f"Bearer {settings.server.bearer_token}"

    # Piping the REPL into a file must not produce a screenful of carriage
    # returns, and a non-interactive caller has nothing to do with progress.
    streaming = sys.stdout.isatty()
    history = PromptHistory(default_history_file())
    if history.available and sys.stdin.isatty():
        history.load()
    session_id: str | None = None
    last_turn: dict | None = None
    base_url = f"http://{settings.server.host}:{settings.server.port}"
    with httpx.Client(base_url=base_url, headers=headers, timeout=settings.llm.timeout_s) as client:
        partition_note = f" [{args.partition}]" if args.partition else ""
        print(f"connected to {base_url}{partition_note} — /help, empty line or Ctrl-D to quit")
        while True:
            before = history.length()
            try:
                message = input("you> ")
            except (EOFError, KeyboardInterrupt):
                print()
                return
            history.reconcile(before, message, record=True)
            if not message.strip():
                return
            if message.startswith("/"):
                print(_command(client, message, last_turn))
                continue
            payload: dict[str, object] = {"session_id": session_id, "message": message}
            if args.partition is not None:
                payload["partition"] = args.partition
            try:
                turn = (
                    _streamed_turn(client, payload) if streaming else _plain_turn(client, payload)
                )
            except httpx.HTTPError as error:
                print(f"[error] {error}")
                continue
            except _TurnFailedError as failure:
                print(f"[error] {failure}")
                continue
            session_id, last_turn = turn["session_id"], turn
            print(f"assistant> {turn['response']}")


if __name__ == "__main__":
    main()
