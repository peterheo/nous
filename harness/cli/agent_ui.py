"""Dependency-free terminal UI for durable agent tasks."""

from __future__ import annotations

import base64
import json
import re
import shutil
import sys
import textwrap
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

import httpx

from harness.cli.history import PromptHistory, install_completer, readline_safe_prompt
from harness.store.feedback import CATEGORIES as FEEDBACK_CATEGORIES
from harness.store.feedback import TARGET_KINDS as FEEDBACK_TARGET_KINDS

TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "expired"})
_SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
_ANSI = re.compile(r"\033\[[0-9;]*m")
_INLINE_BOLD = re.compile(r"\*\*(.+?)\*\*")
_HEADING = re.compile(r"^#{1,4}\s+")
_BULLET = re.compile(r"^(\s*)([-*])\s+")
_NUMBERED = re.compile(r"^(\s*)(\d{1,2}[.)])\s+")


@dataclass(frozen=True, slots=True)
class Palette:
    enabled: bool

    def apply(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def bold(self, text: str) -> str:
        return self.apply("1", text)

    def dim(self, text: str) -> str:
        return self.apply("2", text)

    def cyan(self, text: str) -> str:
        return self.apply("36", text)

    def green(self, text: str) -> str:
        return self.apply("32", text)

    def yellow(self, text: str) -> str:
        return self.apply("33", text)

    def red(self, text: str) -> str:
        return self.apply("31", text)


class Console:
    def __init__(
        self,
        *,
        output: TextIO = sys.stdout,
        input_fn: Callable[[str], str] = input,
        menu_input_fn: Callable[[], str] | None = None,
        color: bool | None = None,
        history: PromptHistory | None = None,
    ) -> None:
        self.output = output
        self.input_fn = input_fn
        interactive = bool(getattr(output, "isatty", lambda: False)())
        self.palette = Palette(interactive if color is None else color)
        self.interactive = interactive
        self._transient = False
        self._spinner_index = 0
        self._menu_input_fn = menu_input_fn
        self.history = history if history is not None and history.available else None
        # Prompts pass through readline only when builtin input() reads a tty;
        # only then do ANSI runs need the \001/\002 measurement guards.
        self._readline_prompts = (
            self.history is not None
            and input_fn is input
            and bool(getattr(sys.stdin, "isatty", lambda: False)())
        )
        if self.history is not None:
            self.history.load()

    @property
    def columns(self) -> int:
        try:
            return max(20, shutil.get_terminal_size().columns)
        except (OSError, ValueError):
            return 80

    @property
    def width(self) -> int:
        return max(56, min(self.columns, 100))

    def clear_transient(self) -> None:
        if self._transient:
            self.output.write("\r\033[2K")
            self.output.flush()
            self._transient = False

    def line(self, text: str = "") -> None:
        self.clear_transient()
        self.output.write(f"{text}\n")
        self.output.flush()

    def pulse(self, text: str) -> None:
        if not self.interactive:
            return
        # A pulse must never exceed one terminal row: a wrapped pulse breaks the
        # carriage-return repaint and leaves a stale line behind on every poll.
        limit = self.columns - 2
        if len(_ANSI.sub("", text)) > limit:
            text = _truncate(_ANSI.sub("", text), limit)
        glyph = _SPINNER[self._spinner_index % len(_SPINNER)]
        self._spinner_index += 1
        self.output.write(f"\r\033[2K{self.palette.cyan(glyph)} {text}")
        self.output.flush()
        self._transient = True

    def prompt(self, prompt: str, *, record: bool = True) -> str:
        self.clear_transient()
        if self._readline_prompts:
            prompt = readline_safe_prompt(prompt)
        before = self.history.length() if self.history is not None else 0
        value = self.input_fn(prompt)
        if self.history is not None:
            self.history.reconcile(before, value, record=record)
        return value

    @staticmethod
    def _terminal_menu_key(descriptor: int) -> str:
        import os
        import select

        first = os.read(descriptor, 1).decode(errors="ignore")
        if first != "\x1b":
            return first
        # Arrow keys arrive as a three-byte escape sequence. A short readiness
        # timeout keeps a lone Escape key from blocking the confirmation gate.
        tail = ""
        for _index in range(2):
            ready, _writable, _errors = select.select([descriptor], [], [], 0.05)
            if not ready:
                break
            tail += os.read(descriptor, 1).decode(errors="ignore")
        return first + tail

    def _menu(self, options: tuple[str, ...], selected: int, read_key: Callable[[], str]) -> int:
        self.line(self.palette.dim("  ↑/↓ select · enter confirm"))
        redraw = False
        while True:
            if redraw:
                self.output.write(f"\033[{len(options)}A")
            for index, option in enumerate(options):
                clear = "\r\033[2K" if redraw else ""
                if index == selected:
                    marker = self.palette.cyan("❯")
                    label = self.palette.bold(option)
                else:
                    marker = " "
                    label = self.palette.dim(option)
                self.output.write(f"{clear}  {marker} {label}\n")
            self.output.flush()
            key = read_key()
            if key in {"\x1b[A", "k"}:
                selected = (selected - 1) % len(options)
                redraw = True
            elif key in {"\x1b[B", "j"}:
                selected = (selected + 1) % len(options)
                redraw = True
            elif key in {"\r", "\n"}:
                return selected
            elif key in {"y", "Y"}:
                return 0
            elif key in {"n", "N"}:
                return min(1, len(options) - 1)
            elif key in {"c", "C"} and len(options) >= 3:
                return 2
            elif len(key) == 1 and key.isdigit() and 1 <= int(key) <= len(options):
                return int(key) - 1
            elif key == "\x03":
                raise KeyboardInterrupt
            elif key in {"", "\x04"}:
                raise EOFError

    def choose(self, options: tuple[str, ...], *, selected: int = 0) -> int | None:
        """Choose an option with arrow keys, or return None for the line-input fallback."""
        if not options:
            raise ValueError("options are required")
        selected = max(0, min(selected, len(options) - 1))
        if self._menu_input_fn is not None:
            return self._menu(options, selected, self._menu_input_fn)
        if not (
            self.interactive
            and self.input_fn is input
            and bool(getattr(sys.stdin, "isatty", lambda: False)())
        ):
            return None
        try:
            import termios
            import tty
        except ImportError:
            return None

        try:
            descriptor = sys.stdin.fileno()
            previous = termios.tcgetattr(descriptor)
        except (AttributeError, OSError, termios.error):
            return None
        try:
            tty.setcbreak(descriptor)
            return self._menu(options, selected, lambda: self._terminal_menu_key(descriptor))
        finally:
            termios.tcsetattr(descriptor, termios.TCSADRAIN, previous)


def _truncate(value: object, width: int = 64) -> str:
    text = str(value).replace("\n", " ")
    return text if len(text) <= width else f"{text[: width - 1]}…"


def _step_glyph(status: str) -> str:
    return {
        "completed": "✓",
        "active": "●",
        "skipped": "–",
        "pending": "○",
    }.get(status, "○")


def _count(value: int, singular: str) -> str:
    return f"{value} {singular if value == 1 else singular + 's'}"


def _age(iso_timestamp: object, *, now: datetime | None = None) -> str:
    """Compact relative age like '4m ago'; empty when the timestamp is unusable."""
    if not isinstance(iso_timestamp, str):
        return ""
    try:
        created = datetime.fromisoformat(iso_timestamp.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    seconds = ((now or datetime.now(UTC)) - created).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return f"{int(seconds // 86400)}d ago"


def _answer_lines(text: str, width: int, palette: Palette) -> list[str]:
    """Render model output for the terminal: headings, bullets, inline bold, dim code."""
    lines: list[str] = []
    in_code = False
    for raw in text.splitlines():
        if raw.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            lines.append(palette.dim(f"  {raw.rstrip()}"))
            continue
        stripped = raw.rstrip()
        if not stripped:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        heading = _HEADING.match(stripped)
        if heading:
            content = _INLINE_BOLD.sub(r"\1", stripped[heading.end() :])
            lines.append(palette.bold(content))
            continue
        bullet = _BULLET.match(stripped)
        numbered = _NUMBERED.match(stripped)
        if bullet:
            indent = bullet.group(1)
            initial = f"{indent}• "
            body = stripped[bullet.end() :]
        elif numbered:
            indent = numbered.group(1)
            initial = f"{indent}{numbered.group(2)} "
            body = stripped[numbered.end() :]
        else:
            initial = ""
            body = stripped
        body = _INLINE_BOLD.sub(lambda match: palette.bold(match.group(1)), body)
        wrapped = textwrap.wrap(
            body,
            width=width,
            initial_indent=initial,
            subsequent_indent=" " * len(initial),
            break_long_words=False,
            break_on_hyphens=False,
        )
        lines.extend(wrapped or [initial.rstrip()])
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def _pulse_text(
    palette: Palette, status: str, detail: dict[str, Any], elapsed: float, width: int = 100
) -> str:
    base = {
        "queued": "Queued",
        "planning": "Planning",
        "running": "Working",
        "waiting_for_tool": "Running a tool",
        "paused": "Paused",
    }.get(status, "Waiting")
    hint = f"({int(elapsed)}s · ctrl-c to detach)"
    # Budget one terminal row: glyph + space (2), ellipsis + space (2), then the hint.
    room_for_step = width - 2 - len(base) - 2 - len(hint) - len(" · ")
    if status in {"running", "waiting_for_tool"} and room_for_step >= 12:
        active = next(
            (step for step in detail.get("steps") or [] if step.get("status") == "active"),
            None,
        )
        if active and active.get("description"):
            base = f"{base} · {_truncate(active['description'], min(room_for_step, 44))}"
    ellipsis = "" if base.endswith("…") else "…"
    if 2 + len(base) + len(ellipsis) + 1 + len(hint) > width:
        return _truncate(f"{base}{ellipsis}", width - 2)
    return f"{base}{ellipsis} {palette.dim(hint)}"


def _action_label(action: dict[str, Any]) -> str:
    tool_id = action.get("tool_id", "tool")
    arguments = action.get("arguments") or {}
    if tool_id == "read_file":
        return f"Read {_truncate(arguments.get('path', '?'))}"
    if tool_id == "search_files":
        pattern = _truncate(arguments.get("pattern", "?"), 40)
        glob = arguments.get("glob")
        return f"Search for {pattern!r}" + (f" in {_truncate(glob, 30)}" if glob else "")
    if tool_id == "write_file":
        content = arguments.get("content", "")
        size = len(content.encode("utf-8")) if isinstance(content, str) else 0
        return f"Write {_truncate(arguments.get('path', '?'))} ({size} bytes)"
    if tool_id == "list_directory":
        return f"List {_truncate(arguments.get('path', '.'))}"
    if tool_id == "file_info":
        return f"Inspect {_truncate(arguments.get('path', '?'))}"
    if tool_id == "get_current_time":
        zone = arguments.get("zone", "local")
        return f"Check current {zone} time"
    if tool_id == "add_duration":
        amount = arguments.get("amount", "?")
        unit = str(arguments.get("unit", "units"))
        if isinstance(amount, int) and abs(amount) == 1 and unit.endswith("s"):
            unit = unit[:-1]
        return f"Add {amount} {unit}"
    if tool_id == "calculate":
        return "Calculate"
    if tool_id == "web_search":
        return "Search the web"
    if tool_id == "web_fetch":
        return "Read web page"
    if tool_id == "create_reminder":
        return "Create reminder"
    return str(tool_id).replace("_", " ").capitalize()


def _error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return response.text.strip() or f"HTTP {response.status_code}"
    detail = body.get("detail") if isinstance(body, dict) else None
    return str(detail or f"HTTP {response.status_code}")


def _frame(console: Console, title: str, rows: list[str], *, tone: str = "yellow") -> None:
    """Draw a titled box. Rows must be plain text; they are truncated, never wrapped."""
    color = getattr(console.palette, tone)
    inner = max([len(title) + 2, 24, *(len(row) for row in rows)])
    inner = min(inner, console.width - 4)
    console.line(color(f"╭─ {title} " + "─" * (inner - len(title) - 1) + "╮"))
    for row in rows:
        console.line(f"{color('│')} {_truncate(row, inner).ljust(inner)} {color('│')}")
    console.line(color("╰" + "─" * (inner + 2) + "╯"))


def _banner(
    console: Console,
    workspace: Path,
    *,
    meta: dict[str, str] | None = None,
    connected: bool | None = None,
) -> None:
    palette = console.palette
    meta = meta or {}
    version = meta.get("version", "")
    title = f"✳ Nous{f' v{version}' if version else ''} — local personal agent"
    facts: list[tuple[str, str]] = []
    if meta.get("model"):
        facts.append(("Model", meta["model"]))
    facts.append(("Workspace", str(workspace)))
    if meta.get("endpoint"):
        if connected is None:
            api = meta["endpoint"]
        elif connected:
            api = f"● connected · {meta['endpoint']}"
        else:
            api = f"○ unreachable · {meta['endpoint']}"
        facts.append(("API", api))
    label_width = max(len(label) for label, _ in facts)
    rows = [title, ""] + [f"{label.ljust(label_width)}  {value}" for label, value in facts]
    inner = min(max(len(row) for row in rows), console.width - 4)
    rows = [_truncate(row, inner) for row in rows]
    console.line(palette.dim("╭" + "─" * (inner + 2) + "╮"))
    for index, row in enumerate(rows):
        if index == 0:
            body = palette.bold(row.ljust(inner))
        elif connected is False and row.startswith("API"):
            body = palette.red(row.ljust(inner))
        else:
            body = palette.dim(row.ljust(inner))
        console.line(f"{palette.dim('│')} {body} {palette.dim('│')}")
    console.line(palette.dim("╰" + "─" * (inner + 2) + "╯"))
    console.line(
        palette.dim("Type a request · ↑↓ history · tab completes commands · /help · ctrl-c quits")
    )


class AgentUI:
    """Render task snapshots incrementally and handle durable user gates."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        console: Console,
        workspace: str | Path,
        poll_interval: float = 0.5,
        sleep_fn: Callable[[float], None] = time.sleep,
        meta: dict[str, str] | None = None,
    ) -> None:
        self.client = client
        self.console = console
        self.workspace = Path(workspace).expanduser()
        self.poll_interval = poll_interval
        self.sleep_fn = sleep_fn
        self.meta = meta or {}
        self._previous: dict[str, Any] | None = None
        self._handled_wait: tuple[object, ...] | None = None

    def ping(self) -> bool:
        try:
            return self.client.get("/health", timeout=2.0).status_code == 200
        except httpx.HTTPError:
            return False

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self.client.request(method, path, **kwargs)
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as error:
            raise RuntimeError(_error_detail(error.response)) from error
        except httpx.ConnectError as error:
            endpoint = str(self.client.base_url).rstrip("/")
            raise RuntimeError(
                f"Cannot reach Nous at {endpoint}. Check that the local service is running."
            ) from error
        except httpx.TimeoutException as error:
            raise RuntimeError(
                "Nous did not respond in time. The task can be retried safely."
            ) from error
        except httpx.HTTPError as error:
            raise RuntimeError(str(error)) from error

    def create(self, goal: str, *, session_id: str | None = None) -> str:
        response = self._request("POST", "/task", json={"goal": goal, "session_id": session_id})
        task_id = str(response.json()["task_id"])
        self.console.line(self.console.palette.dim(f"task {task_id}"))
        return task_id

    def create_session(self, *, resume: bool = False) -> tuple[str, bool]:
        """Open a conversation; return its id and whether it is an existing one."""
        response = self._request("POST", "/task-session", json={"resume": resume})
        payload = response.json()
        return str(payload["session_id"]), bool(payload.get("resumed", False))

    def _render_plan(self, detail: dict[str, Any]) -> None:
        steps = detail.get("steps") or []
        if not steps:
            return
        self.console.line()
        self.console.line(self.console.palette.bold("Plan"))
        for step in steps:
            status = step.get("status", "pending")
            glyph = _step_glyph(status)
            description = _truncate(step.get("description", ""), 88)
            if status == "completed":
                line = self.console.palette.green(f"  {glyph} {description}")
            elif status == "active":
                line = self.console.palette.cyan(f"  {glyph} {description}")
            else:
                line = self.console.palette.dim(f"  {glyph} {description}")
            self.console.line(line)

    def _render_step_changes(self, previous: dict[str, Any], detail: dict[str, Any]) -> None:
        prior = {step["step_id"]: step for step in previous.get("steps") or []}
        for step in detail.get("steps") or []:
            old = prior.get(step["step_id"])
            if old is None or old.get("status") == step.get("status"):
                continue
            glyph = _step_glyph(step["status"])
            description = _truncate(step["description"], 88)
            if step["status"] == "completed":
                self.console.line(self.console.palette.green(f"  {glyph} {description}"))
            elif step["status"] == "active":
                self.console.line(self.console.palette.cyan(f"  {glyph} {description}"))

    def _render_action(self, action: dict[str, Any], *, seen_pending: bool) -> None:
        """Two-tier rendering: `⏺ label` when a call starts, `  ⎿ outcome` when it settles."""
        status = action.get("status")
        palette = self.console.palette
        label = _action_label(action)
        if status == "pending":
            self.console.line(f"  {palette.cyan('⏺')} {label}")
            return
        if not seen_pending:
            glyph = palette.green("⏺") if status == "completed" else palette.red("⏺")
            self.console.line(f"  {glyph} {label}")
        if status == "completed":
            self.console.line(f"    {palette.dim('⎿ Done')}")
        elif status == "cancelled":
            self.console.line(f"    {palette.dim('⎿ Cancelled')}")
        else:
            receipt = action.get("receipt") or {}
            reason = _truncate(receipt.get("error") or status, 60)
            self.console.line(f"    {palette.red(f'⎿ {reason}')}")

    def _render_actions(self, previous: dict[str, Any] | None, detail: dict[str, Any]) -> None:
        prior = {action["action_id"]: action for action in (previous or {}).get("actions") or []}
        for action in detail.get("actions") or []:
            old = prior.get(action["action_id"])
            if old is not None and old.get("status") == action.get("status"):
                continue
            self._render_action(
                action,
                seen_pending=old is not None and old.get("status") == "pending",
            )

    def _render_status(self, previous: dict[str, Any] | None, detail: dict[str, Any]) -> None:
        task = detail["task"]
        old_status = (previous or {}).get("task", {}).get("status")
        status = task["status"]
        if status == old_status:
            return
        labels = {
            "queued": "Queued",
            "planning": "Planning",
            "running": "Working",
            "waiting_for_tool": "Running tool",
            "waiting_for_user": "Waiting for you",
            "paused": "Paused",
        }
        if self.console.interactive and status in {
            "queued",
            "planning",
            "running",
            "waiting_for_tool",
        }:
            return
        if status in labels:
            self.console.line(f"{self.console.palette.cyan('●')} {labels[status]}")

    def _render_memory(self, previous: dict[str, Any] | None, detail: dict[str, Any]) -> None:
        current = detail.get("memory_retrieval")
        if current is None or current == (previous or {}).get("memory_retrieval"):
            return
        if current.get("status") == "degraded":
            reason = current.get("reason", "error")
            self.console.line(self.console.palette.yellow(f"  Memory unavailable · {reason}"))
            return
        admitted = len(current.get("admitted_memory_ids") or [])
        if admitted:
            label = _count(admitted, "relevant fact")
            self.console.line(self.console.palette.dim(f"  Memory · {label}"))

    def render(self, detail: dict[str, Any]) -> None:
        previous = self._previous
        self._render_status(previous, detail)
        self._render_memory(previous, detail)
        old_plan = (previous or {}).get("task", {}).get("plan_id")
        new_plan = detail["task"].get("plan_id")
        if new_plan and new_plan != old_plan:
            self._render_plan(detail)
        elif previous is not None:
            self._render_step_changes(previous, detail)
        self._render_actions(previous, detail)
        self._previous = detail

    def _confirmation_action(self, detail: dict[str, Any]) -> dict[str, Any] | None:
        action_id = detail["task"].get("pending_action_id")
        for action in detail.get("actions") or []:
            if (
                action.get("action_id") == action_id
                and action.get("requires_confirmation")
                and not action.get("confirmed_at")
            ):
                return action
        return None

    def _confirm_prompt(self, task_id: str, action: dict[str, Any]) -> bool:
        console = self.console
        console.line(f"  {console.palette.bold('Do you want to proceed?')}")
        try:
            choice = console.choose(
                ("Yes, run it", "No, keep it waiting", "Cancel the task"),
                selected=1,
            )
            if choice is None:
                console.line(f"  {console.palette.cyan('1.')} Yes, run it")
                console.line(f"  {console.palette.dim('2.')} No, keep it waiting")
                console.line(f"  {console.palette.dim('3.')} Cancel the task")
                answer = (
                    console.prompt(f"{console.palette.cyan('❯')} ", record=False).strip().lower()
                )
            else:
                answer = str(choice + 1)
        except EOFError:
            console.line(console.palette.dim(f"Detached; task remains waiting ({task_id})"))
            return False
        if answer in {"1", "y", "yes"}:
            self._request(
                "POST",
                f"/task/{task_id}/confirm",
                json={"action_id": action["action_id"]},
            )
            console.line(console.palette.green("✓ Approved exact action"))
            return True
        if answer in {"3", "c", "cancel"}:
            self._request("POST", f"/task/{task_id}/cancel")
            return True
        console.line(console.palette.dim(f"Detached; task remains waiting ({task_id})"))
        return False

    def _handle_waiting(self, task_id: str, detail: dict[str, Any]) -> bool:
        task = detail["task"]
        action = self._confirmation_action(detail)
        signature: tuple[object, ...]
        if action is not None:
            signature = (
                "confirm",
                action["action_id"],
                action.get("arguments_hash"),
                action.get("disclosure_hash"),
            )
        else:
            signature = ("reply", task.get("result"), task.get("version"))
        if signature == self._handled_wait:
            return True
        self._handled_wait = signature

        self.console.line()
        if action is not None:
            external_call = next(
                (
                    call
                    for call in detail.get("external_calls") or []
                    if call.get("action_id") == action["action_id"]
                ),
                None,
            )
            if external_call is not None:
                categories = ", ".join(external_call.get("data_categories") or [])
                _frame(
                    self.console,
                    "External action confirmation required",
                    [
                        f"Action    {_action_label(action)}",
                        f"Provider  {external_call.get('provider', '?')}",
                        f"Host      {external_call.get('host', '?')}",
                        f"Sends     {categories or 'unspecified'}",
                    ],
                )
                return self._confirm_prompt(task_id, action)
            path = (action.get("arguments") or {}).get("path", "?")
            prior = action.get("prior_state") or {}
            prior_content = str(prior.get("content", ""))
            if prior.get("content_encoding") == "base64":
                try:
                    old_bytes = len(base64.b64decode(prior_content, validate=True))
                except ValueError:
                    old_bytes = 0
            else:
                old_bytes = len(prior_content.encode("utf-8"))
            new_content = (action.get("arguments") or {}).get("content", "")
            new_bytes = len(new_content.encode("utf-8")) if isinstance(new_content, str) else 0
            _frame(
                self.console,
                "Overwrite confirmation required",
                [
                    f"File      {path}",
                    f"Existing  {old_bytes} bytes → New {new_bytes} bytes",
                ],
            )
            return self._confirm_prompt(task_id, action)

        question = task.get("result") or "The agent needs more information."
        self.console.line(self.console.palette.yellow("? Nous needs your input"))
        for line in _answer_lines(str(question), self.console.width - 4, self.console.palette):
            self.console.line(f"  {line}")
        try:
            answer = self.console.prompt(f"{self.console.palette.cyan('❯')} ").strip()
        except EOFError:
            self.console.line(self.console.palette.dim(f"Detached ({task_id})"))
            return False
        if not answer:
            self.console.line(
                self.console.palette.dim(f"Detached; task remains waiting ({task_id})")
            )
            return False
        self._request("POST", f"/task/{task_id}/reply", json={"answer": answer})
        return True

    def _render_terminal(self, detail: dict[str, Any], elapsed: float) -> None:
        task = detail["task"]
        status = task["status"]
        palette = self.console.palette
        self.console.line()
        if status == "cancelled":
            self.console.line(palette.dim("Cancelled"))
        elif status == "expired":
            self.console.line(palette.red("✗ Deadline expired"))
        elif status != "completed":
            self.console.line(palette.red("✗ Failed"))
        if task.get("result"):
            result = task["result"]
            try:
                parsed = json.loads(result)
            except (json.JSONDecodeError, TypeError):
                parsed = None
            if isinstance(parsed, dict) and parsed.get("reason"):
                lines = [str(parsed["reason"])]
                # Effects first: what the task already did outranks why it
                # stopped. Reporting the stop alone once let a real calendar
                # write read as "nothing happened" (task_5c3dc0b5).
                performed = parsed.get("performed_effects") or []
                if performed:
                    tools = ", ".join(str(effect.get("tool_id")) for effect in performed)
                    lines.append(f"Already performed: {tools}")
                completed = parsed.get("completed_steps") or []
                if completed:
                    lines.append(f"Completed before stop: {', '.join(completed)}")
            else:
                lines = _answer_lines(str(result), self.console.width - 2, palette)
            for index, line in enumerate(lines):
                if index == 0 and status == "completed":
                    self.console.line(f"{palette.cyan('⏺')} {line}")
                elif status == "completed":
                    self.console.line(f"  {line}")
                else:
                    self.console.line(line)
        spent = task.get("spent") or {}
        decisions = int(spent.get("steps", 0))
        tool_calls = int(spent.get("tool_calls", 0))
        summary = (
            f"{_count(decisions, 'decision')} · {_count(tool_calls, 'tool call')} · {elapsed:.1f}s"
        )
        prefix = "✓ Done · " if status == "completed" else f"{task['task_id']} · "
        self.console.line(self.console.palette.dim(prefix + summary))

    def watch(self, task_id: str) -> dict[str, Any] | None:
        self._previous = None
        self._handled_wait = None
        started = time.monotonic()
        last_status = ""
        try:
            while True:
                detail = self._request("GET", f"/task/{task_id}").json()
                self.render(detail)
                task = detail["task"]
                status = task["status"]
                if status in TERMINAL_STATUSES:
                    self.console.clear_transient()
                    self._render_terminal(detail, time.monotonic() - started)
                    return detail
                if status == "waiting_for_user" and not self._handle_waiting(task_id, detail):
                    return None
                if status != last_status and not self.console.interactive:
                    last_status = status
                self.console.pulse(
                    _pulse_text(
                        self.console.palette,
                        status,
                        detail,
                        time.monotonic() - started,
                        self.console.columns,
                    )
                )
                self.sleep_fn(self.poll_interval)
        except KeyboardInterrupt:
            self.console.clear_transient()
            self.console.line()
            try:
                answer = (
                    self.console.prompt(
                        f"Task {task_id} is durable and keeps running. [d]etach / [c]ancel: ",
                        record=False,
                    )
                    .strip()
                    .lower()
                )
            except (EOFError, KeyboardInterrupt):
                answer = "detach"
            if answer in {"c", "cancel"}:
                self._request("POST", f"/task/{task_id}/cancel")
                self.console.line(self.console.palette.dim("Cancellation requested."))
            else:
                self.console.line(self.console.palette.dim(f"Detached ({task_id})"))
            return None


SHELL_COMMANDS = (
    "/new",
    "/tasks",
    "/status",
    "/clear",
    "/watch",
    "/cancel",
    "/wrong",
    "/help",
    "/quit",
)


def _file_task_feedback(ui: AgentUI, argument: str, last_task_id: str | None) -> str:
    """File a fix-list note about a task or one of its tool calls.

    Defaults to the task just watched, since that is what "/wrong" means the
    moment a run finishes. `action:<id>` names a single dispatch instead — the
    one shape that can later be escalated into Phase 9 trust evidence.
    """
    head, _, rest = argument.partition(" ")
    target_kind, target_id, note = "task", last_task_id, argument
    if ":" in head:
        kind, _, identifier = head.partition(":")
        if kind not in FEEDBACK_TARGET_KINDS or not identifier:
            return ui.console.palette.red(
                f"Target must be {'|'.join(FEEDBACK_TARGET_KINDS)} followed by ':id'."
            )
        target_kind, target_id, note = kind, identifier, rest
        head, _, rest = note.partition(" ")
    category = "wrong_answer"
    if head in FEEDBACK_CATEGORIES:
        category, note = head, rest
    note = note.strip()
    if target_id is None:
        return ui.console.palette.yellow("No task yet. Name one: /wrong task:<id> <what to fix>")
    if not note:
        return ui.console.palette.yellow(f"Say what was wrong: /wrong {category} <what to fix>")
    try:
        response = ui._request(
            "POST",
            "/feedback",
            json={
                "target_kind": target_kind,
                "target_id": target_id,
                "category": category,
                "note": note,
                "source": "cli",
            },
        )
    except RuntimeError as error:
        return ui.console.palette.red(f"Could not file that: {error}")
    return ui.console.palette.green(f"✓ Filed {response.json()['feedback_id']} · {category}")


def shell_help(console: Console) -> None:
    console.line(console.palette.bold("Commands"))
    entries = (
        ("/new", "start a fresh conversation"),
        ("/tasks", "list recent tasks"),
        ("/status", "connection, model, and session info"),
        ("/clear", "clear the screen"),
        ("/watch <task-id>", "attach to a task"),
        ("/cancel <task-id>", "cancel a task"),
        ("/wrong <note>", "mark the last task wrong, for the fix list"),
        ("/help", "show this help"),
        ("/quit", "exit; durable tasks keep running"),
    )
    for command, description in entries:
        console.line(
            f"  {console.palette.cyan(command.ljust(18))}{console.palette.dim(description)}"
        )
    console.line()
    console.line(
        console.palette.dim("  ↑↓ command history · tab completes commands · ctrl-c interrupts")
    )


def _shell_status(ui: AgentUI, session_id: str | None) -> None:
    console = ui.console
    connected = ui.ping()
    try:
        tasks = ui._request("GET", "/tasks").json()
    except RuntimeError:
        tasks = []
    active = sum(
        1
        for task in tasks
        if isinstance(task, dict) and task.get("status") not in TERMINAL_STATUSES
    )
    console.line(console.palette.bold("Status"))
    endpoint = ui.meta.get("endpoint") or str(ui.client.base_url)
    api = f"● connected · {endpoint}" if connected else f"○ unreachable · {endpoint}"
    rows = [
        ("API", api),
        ("Model", ui.meta.get("model", "unknown")),
        ("Version", ui.meta.get("version", "unknown")),
        ("Workspace", str(ui.workspace)),
        ("Session", session_id or "none yet (starts with your first request)"),
        ("Tasks", f"{active} active · {len(tasks)} recent"),
    ]
    tone = console.palette.green if connected else console.palette.red
    for label, value in rows:
        rendered = tone(value) if label == "API" else value
        console.line(f"  {console.palette.dim(label.ljust(9))}  {rendered}")


def _render_recent_tasks(console: Console, tasks: list[dict[str, Any]]) -> None:
    if not tasks:
        console.line(console.palette.dim("No tasks yet."))
        return
    console.line(console.palette.bold("Recent tasks"))
    glyphs = {
        "completed": console.palette.green("✓"),
        "failed": console.palette.red("×"),
        "cancelled": console.palette.dim("–"),
        "expired": console.palette.red("×"),
    }
    for task in reversed(tasks[-10:]):
        glyph = glyphs.get(task["status"], console.palette.cyan("●"))
        console.line(f"  {glyph} {_truncate(task['goal'], 72)}")
        age = _age(task.get("created_at"))
        detail = " · ".join(part for part in (task["task_id"], task["status"], age) if part)
        console.line(console.palette.dim(f"    {detail}"))


def run_shell(
    ui: AgentUI,
    *,
    session_id: str | None = None,
) -> None:
    console = ui.console
    install_completer(SHELL_COMMANDS)
    _banner(console, ui.workspace, meta=ui.meta, connected=ui.ping())
    shell_session_id = session_id
    last_task_id: str | None = None
    interrupted = False
    while True:
        try:
            goal = console.prompt(f"\n{console.palette.cyan('❯')} ").strip()
        except EOFError:
            console.line()
            return
        except KeyboardInterrupt:
            if interrupted:
                console.line()
                return
            interrupted = True
            console.line(console.palette.dim("\nPress ctrl-c again to quit"))
            continue
        interrupted = False
        if not goal:
            continue
        if goal in {"/quit", "/exit"}:
            return
        if goal == "/help":
            shell_help(console)
            continue
        if goal == "/new":
            try:
                shell_session_id, _ = ui.create_session()
                console.line(console.palette.green("✓ New conversation started"))
            except RuntimeError as error:
                console.line(console.palette.red(f"Could not start a new conversation: {error}"))
            continue
        if goal == "/tasks":
            try:
                tasks_response = ui._request("GET", "/tasks").json()
            except RuntimeError as error:
                console.line(console.palette.red(f"Could not list tasks: {error}"))
                continue
            _render_recent_tasks(console, tasks_response)
            continue
        if goal == "/status":
            _shell_status(ui, shell_session_id)
            continue
        if goal == "/clear":
            console.output.write("\033[2J\033[H")
            console.output.flush()
            _banner(console, ui.workspace, meta=ui.meta, connected=ui.ping())
            continue
        command, separator, argument = goal.partition(" ")
        if command == "/watch" and separator and argument.strip():
            ui.watch(argument.strip())
            continue
        if command == "/cancel" and separator and argument.strip():
            ui._request("POST", f"/task/{argument.strip()}/cancel")
            console.line(console.palette.dim("Cancellation requested."))
            continue
        if command == "/wrong":
            console.line(_file_task_feedback(ui, argument.strip(), last_task_id))
            continue
        if goal.startswith("/"):
            console.line(console.palette.yellow("Unknown command. /help lists commands."))
            continue
        try:
            if shell_session_id is None:
                # Relaunching a terminal is not a new conversation. Without this
                # the shell minted a fresh session every start, so the
                # prior-task context was empty and questions about earlier
                # requests had nothing to read. `/new` is how you opt out.
                shell_session_id, resumed = ui.create_session(resume=True)
                if resumed:
                    console.line(
                        console.palette.dim(
                            "↩ continuing your last conversation · /new starts fresh"
                        )
                    )
            task_id = ui.create(goal, session_id=shell_session_id)
            last_task_id = task_id
            ui.watch(task_id)
        except RuntimeError as error:
            console.line(console.palette.red(f"Error: {error}"))
