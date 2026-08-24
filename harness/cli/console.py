"""Terminal rendering primitives: color palette, the output/input surface, and
the pure text-formatting helpers `agent_ui.py` renders task state through."""

from __future__ import annotations

import json
import re
import shutil
import sys
import textwrap
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TextIO

import httpx

from harness.cli.history import PromptHistory, readline_safe_prompt

_SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
_ANSI = re.compile(r"\033\[[0-9;]*m")
_INLINE_BOLD = re.compile(r"\*\*(.+?)\*\*")
_HEADING = re.compile(r"^#{1,4}\s+")
_BULLET = re.compile(r"^(\s*)([-*])\s+")
_NUMBERED = re.compile(r"^(\s*)(\d{1,2}[.)])\s+")


ThemeToken = Literal[
    "emphasis",
    "muted",
    "accent",
    "success",
    "warning",
    "danger",
    "info",
    "heading",
    "border",
    "frame_title",
    "step_active",
    "step_done",
    "step_pending",
    "hint",
    "code",
]


@dataclass(frozen=True, slots=True)
class Theme:
    # Tone — the semantic level of a message.
    emphasis: str = "1"
    muted: str = "2"
    accent: str = "36"
    success: str = "32"
    warning: str = "33"
    danger: str = "31"
    info: str = "34"
    # Structure — surfaces that frame other output.
    heading: str = "1;36"
    border: str = "2"
    frame_title: str = "33"
    # Task rendering — plan step states.
    step_active: str = "36"
    step_done: str = "32"
    step_pending: str = "2"
    # Ancillary text.
    hint: str = "2"
    code: str = "2"


DEFAULT_THEME: Theme = Theme()


@dataclass(frozen=True, slots=True)
class Palette:
    enabled: bool
    theme: Theme = DEFAULT_THEME

    def apply(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def paint(self, token: ThemeToken, text: str) -> str:
        return self.apply(getattr(self.theme, token), text)

    # Legacy aliases, kept as exact synonyms of the tokens above.
    def bold(self, text: str) -> str:
        return self.paint("emphasis", text)

    def dim(self, text: str) -> str:
        return self.paint("muted", text)

    def cyan(self, text: str) -> str:
        return self.paint("accent", text)

    def green(self, text: str) -> str:
        return self.paint("success", text)

    def yellow(self, text: str) -> str:
        return self.paint("warning", text)

    def red(self, text: str) -> str:
        return self.paint("danger", text)


class Console:
    def __init__(
        self,
        *,
        output: TextIO = sys.stdout,
        input_fn: Callable[[str], str] = input,
        menu_input_fn: Callable[[], str] | None = None,
        color: bool | None = None,
        history: PromptHistory | None = None,
        theme: Theme | None = None,
    ) -> None:
        self.output = output
        self.input_fn = input_fn
        interactive = bool(getattr(output, "isatty", lambda: False)())
        self.palette = Palette(interactive if color is None else color, theme or DEFAULT_THEME)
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

    def _emit(self, glyph: str, token: ThemeToken, text: str) -> None:
        self.line(self.palette.paint(token, f"{glyph} {text}"))

    def info(self, text: str) -> None:
        self._emit("◆", "info", text)

    def success(self, text: str) -> None:
        self._emit("✓", "success", text)

    def warning(self, text: str) -> None:
        self._emit("⚠", "warning", text)

    def error(self, text: str) -> None:
        self._emit("✗", "danger", text)

    def header(self, text: str) -> None:
        self.line()
        self._emit("◆", "heading", text)

    def pulse(self, text: str) -> None:
        if not self.interactive:
            return
        # A pulse must never exceed one terminal row: a wrapped pulse breaks the
        # carriage-return repaint and leaves a stale line behind on every poll.
        limit = self.columns - 2
        if len(_ANSI.sub("", text)) > limit:
            text = truncate(_ANSI.sub("", text), limit)
        glyph = _SPINNER[self._spinner_index % len(_SPINNER)]
        self._spinner_index += 1
        self.output.write(f"\r\033[2K{self.palette.paint('accent', glyph)} {text}")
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

    @staticmethod
    def _menu_move(key: str, option_count: int, selected: int) -> int | None:
        """Return the new selection for an arrow/vim movement key, else None."""
        if key in {"\x1b[A", "k"}:
            return (selected - 1) % option_count
        if key in {"\x1b[B", "j"}:
            return (selected + 1) % option_count
        return None

    @staticmethod
    def _menu_result(key: str, option_count: int, selected: int) -> int | None:
        """Return the confirmed index for a key that ends the menu, else None."""
        if key in {"\r", "\n"}:
            return selected
        if key in {"y", "Y"}:
            return 0
        if key in {"n", "N"}:
            return min(1, option_count - 1)
        if key in {"c", "C"} and option_count >= 3:
            return 2
        if len(key) == 1 and key.isdigit() and 1 <= int(key) <= option_count:
            return int(key) - 1
        if key == "\x03":
            raise KeyboardInterrupt
        if key in {"", "\x04"}:
            raise EOFError
        return None

    def _menu(self, options: tuple[str, ...], selected: int, read_key: Callable[[], str]) -> int:
        self.line(self.palette.paint("muted", "  ↑/↓ select · enter confirm"))
        redraw = False
        while True:
            if redraw:
                self.output.write(f"\033[{len(options)}A")
            for index, option in enumerate(options):
                clear = "\r\033[2K" if redraw else ""
                if index == selected:
                    marker = self.palette.paint("accent", "❯")
                    label = self.palette.paint("emphasis", option)
                else:
                    marker = " "
                    label = self.palette.paint("muted", option)
                self.output.write(f"{clear}  {marker} {label}\n")
            self.output.flush()
            key = read_key()
            moved = self._menu_move(key, len(options), selected)
            if moved is not None:
                selected = moved
                redraw = True
                continue
            result = self._menu_result(key, len(options), selected)
            if result is not None:
                return result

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


def truncate(value: object, width: int = 64) -> str:
    text = str(value).replace("\n", " ")
    return text if len(text) <= width else f"{text[: width - 1]}…"


def step_glyph(status: str) -> str:
    return {
        "completed": "✓",
        "active": "●",
        "skipped": "–",
        "pending": "○",
    }.get(status, "○")


def count(value: int, singular: str) -> str:
    return f"{value} {singular if value == 1 else singular + 's'}"


def age(iso_timestamp: object, *, now: datetime | None = None) -> str:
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


def answer_lines(text: str, width: int, palette: Palette) -> list[str]:
    """Render model output for the terminal: headings, bullets, inline bold, dim code."""
    lines: list[str] = []
    in_code = False
    for raw in text.splitlines():
        if raw.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            lines.append(palette.paint("code", f"  {raw.rstrip()}"))
            continue
        stripped = raw.rstrip()
        if not stripped:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        heading = _HEADING.match(stripped)
        if heading:
            content = _INLINE_BOLD.sub(r"\1", stripped[heading.end() :])
            lines.append(palette.paint("emphasis", content))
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
        body = _INLINE_BOLD.sub(lambda match: palette.paint("emphasis", match.group(1)), body)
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


def pulse_text(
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
            base = f"{base} · {truncate(active['description'], min(room_for_step, 44))}"
    ellipsis = "" if base.endswith("…") else "…"
    if 2 + len(base) + len(ellipsis) + 1 + len(hint) > width:
        return truncate(f"{base}{ellipsis}", width - 2)
    return f"{base}{ellipsis} {palette.paint('hint', hint)}"


def _label_read_file(arguments: dict[str, Any]) -> str:
    return f"Read {truncate(arguments.get('path', '?'))}"


def _label_search_files(arguments: dict[str, Any]) -> str:
    pattern = truncate(arguments.get("pattern", "?"), 40)
    glob = arguments.get("glob")
    return f"Search for {pattern!r}" + (f" in {truncate(glob, 30)}" if glob else "")


def _label_write_file(arguments: dict[str, Any]) -> str:
    content = arguments.get("content", "")
    size = len(content.encode("utf-8")) if isinstance(content, str) else 0
    return f"Write {truncate(arguments.get('path', '?'))} ({size} bytes)"


def _label_list_directory(arguments: dict[str, Any]) -> str:
    return f"List {truncate(arguments.get('path', '.'))}"


def _label_file_info(arguments: dict[str, Any]) -> str:
    return f"Inspect {truncate(arguments.get('path', '?'))}"


def _label_get_current_time(arguments: dict[str, Any]) -> str:
    zone = arguments.get("zone", "local")
    return f"Check current {zone} time"


def _label_add_duration(arguments: dict[str, Any]) -> str:
    amount = arguments.get("amount", "?")
    unit = str(arguments.get("unit", "units"))
    if isinstance(amount, int) and abs(amount) == 1 and unit.endswith("s"):
        unit = unit[:-1]
    return f"Add {amount} {unit}"


_ACTION_LABELS: dict[str, Callable[[dict[str, Any]], str]] = {
    "read_file": _label_read_file,
    "search_files": _label_search_files,
    "write_file": _label_write_file,
    "list_directory": _label_list_directory,
    "file_info": _label_file_info,
    "get_current_time": _label_get_current_time,
    "add_duration": _label_add_duration,
    "calculate": lambda _arguments: "Calculate",
    "web_search": lambda _arguments: "Search the web",
    "web_fetch": lambda _arguments: "Read web page",
    "create_reminder": lambda _arguments: "Create reminder",
}


def action_label(action: dict[str, Any]) -> str:
    tool_id = action.get("tool_id", "tool")
    arguments = action.get("arguments") or {}
    formatter = _ACTION_LABELS.get(str(tool_id))
    if formatter is not None:
        return formatter(arguments)
    return str(tool_id).replace("_", " ").capitalize()


def error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return response.text.strip() or f"HTTP {response.status_code}"
    detail = body.get("detail") if isinstance(body, dict) else None
    return str(detail or f"HTTP {response.status_code}")


def frame(
    console: Console, title: str, rows: list[str], *, tone: ThemeToken = "frame_title"
) -> None:
    """Draw a titled box. Rows must be plain text; they are truncated, never wrapped."""
    inner = max([len(title) + 2, 24, *(len(row) for row in rows)])
    inner = min(inner, console.width - 4)
    console.line(console.palette.paint(tone, f"╭─ {title} " + "─" * (inner - len(title) - 1) + "╮"))
    for row in rows:
        border = console.palette.paint(tone, "│")
        console.line(f"{border} {truncate(row, inner).ljust(inner)} {border}")
    console.line(console.palette.paint(tone, "╰" + "─" * (inner + 2) + "╯"))


@dataclass(frozen=True, slots=True)
class BannerFacts:
    # From GET /overview; all None when the call failed or was skipped.
    tools_builtin: int | None = None
    tools_external: int | None = None
    memory_facts: int | None = None
    core_tokens: int | None = None
    core_budget_tokens: int | None = None
    active_tasks: int | None = None
    total_tasks: int | None = None
    # From the local filesystem.
    branch: str | None = None


def _banner_facts_rows(facts: BannerFacts | None) -> list[tuple[str, str]]:
    """The Tools/Memory/Tasks rows, each present only when its API call succeeded."""
    if facts is None:
        return []
    rows: list[tuple[str, str]] = []
    if facts.tools_builtin is not None:
        rows.append(("Tools", f"{facts.tools_builtin} builtin · {facts.tools_external} external"))
    if facts.memory_facts is not None:
        memory_value = f"{facts.memory_facts} facts"
        if facts.core_budget_tokens:
            memory_value += f" · core {facts.core_tokens}/{facts.core_budget_tokens} tok"
        rows.append(("Memory", memory_value))
    if facts.active_tasks is not None:
        rows.append(("Tasks", f"{facts.active_tasks} active · {facts.total_tasks} recent"))
    return rows


def banner(
    console: Console,
    workspace: Path,
    *,
    meta: dict[str, str] | None = None,
    connected: bool | None = None,
    tip: str | None = None,
    facts: BannerFacts | None = None,
) -> None:
    palette = console.palette
    meta = meta or {}
    version = meta.get("version", "")
    title = f"✳ Nous{f' v{version}' if version else ''} — local personal agent"
    entries: list[tuple[str, str]] = []
    if meta.get("model"):
        entries.append(("Model", meta["model"]))
    entries.append(("Workspace", str(workspace)))
    if facts is not None and facts.branch is not None:
        entries.append(("Branch", facts.branch))
    if meta.get("endpoint"):
        if connected is None:
            api = meta["endpoint"]
        elif connected:
            api = f"● connected · {meta['endpoint']}"
        else:
            api = f"○ unreachable · {meta['endpoint']}"
        entries.append(("API", api))
    entries.extend(_banner_facts_rows(facts))
    label_width = max(len(label) for label, _ in entries)
    rows = [title, ""] + [f"{label.ljust(label_width)}  {value}" for label, value in entries]
    inner = min(max(len(row) for row in rows), console.width - 4)
    rows = [truncate(row, inner) for row in rows]
    console.line(palette.paint("border", "╭" + "─" * (inner + 2) + "╮"))
    for index, row in enumerate(rows):
        if index == 0:
            body = palette.paint("heading", row.ljust(inner))
        elif connected is False and row.startswith("API"):
            body = palette.paint("danger", row.ljust(inner))
        else:
            body = palette.paint("muted", row.ljust(inner))
        console.line(f"{palette.paint('border', '│')} {body} {palette.paint('border', '│')}")
    console.line(palette.paint("border", "╰" + "─" * (inner + 2) + "╯"))
    console.line(
        palette.paint(
            "hint", "Type a request · ↑↓ history · tab completes commands · /help · ctrl-c quits"
        )
    )
    if tip is not None:
        console.line(palette.paint("hint", f"Tip · {tip}"))
