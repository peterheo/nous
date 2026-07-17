"""Dependency-free terminal UI for durable agent tasks."""

from __future__ import annotations

import base64
import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

import httpx

TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "expired"})
_SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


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
        color: bool | None = None,
    ) -> None:
        self.output = output
        self.input_fn = input_fn
        interactive = bool(getattr(output, "isatty", lambda: False)())
        self.palette = Palette(interactive if color is None else color)
        self.interactive = interactive
        self._transient = False
        self._spinner_index = 0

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
        glyph = _SPINNER[self._spinner_index % len(_SPINNER)]
        self._spinner_index += 1
        self.output.write(f"\r\033[2K{self.palette.cyan(glyph)} {text}")
        self.output.flush()
        self._transient = True

    def prompt(self, prompt: str) -> str:
        self.clear_transient()
        return self.input_fn(prompt)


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
    ) -> None:
        self.client = client
        self.console = console
        self.workspace = Path(workspace).expanduser()
        self.poll_interval = poll_interval
        self.sleep_fn = sleep_fn
        self._previous: dict[str, Any] | None = None
        self._handled_wait: tuple[object, ...] | None = None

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

    def create_session(self) -> str:
        response = self._request("POST", "/task-session")
        return str(response.json()["session_id"])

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

    def _render_action(self, action: dict[str, Any], *, changed: bool) -> None:
        status = action.get("status")
        label = _action_label(action)
        if status == "pending":
            if changed:
                self.console.line(f"  {self.console.palette.cyan('→')} {label}")
            return
        if status == "completed":
            self.console.line(f"  {self.console.palette.green('✓')} {label}")
        elif status == "cancelled":
            self.console.line(f"  {self.console.palette.dim('–')} {label} cancelled")
        else:
            receipt = action.get("receipt") or {}
            reason = receipt.get("error") or status
            self.console.line(f"  {self.console.palette.red('×')} {label}: {_truncate(reason, 60)}")

    def _render_actions(self, previous: dict[str, Any] | None, detail: dict[str, Any]) -> None:
        prior = {action["action_id"]: action for action in (previous or {}).get("actions") or []}
        for action in detail.get("actions") or []:
            old = prior.get(action["action_id"])
            if old is None:
                self._render_action(action, changed=True)
            elif old.get("status") != action.get("status"):
                self._render_action(action, changed=True)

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
                self.console.line(
                    self.console.palette.yellow("External action confirmation required")
                )
                self.console.line(f"  Provider: {external_call.get('provider', '?')}")
                self.console.line(f"  Exact host: {external_call.get('host', '?')}")
                self.console.line(f"  Data leaving this machine: {categories or 'unspecified'}")
                try:
                    answer = (
                        self.console.prompt("Approve? [y]es / [n]ot now / [c]ancel task: ")
                        .strip()
                        .lower()
                    )
                except EOFError:
                    self.console.line(
                        self.console.palette.dim(f"Detached; task remains waiting ({task_id})")
                    )
                    return False
                if answer in {"y", "yes"}:
                    self._request(
                        "POST",
                        f"/task/{task_id}/confirm",
                        json={"action_id": action["action_id"]},
                    )
                    self.console.line(
                        self.console.palette.green("✓ Approved exact external action")
                    )
                    return True
                if answer in {"c", "cancel"}:
                    self._request("POST", f"/task/{task_id}/cancel")
                    return True
                self.console.line(
                    self.console.palette.dim(f"Detached; task remains waiting ({task_id})")
                )
                return False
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
            self.console.line(self.console.palette.yellow("Overwrite confirmation required"))
            self.console.line(f"  File: {path}")
            self.console.line(f"  Existing: {old_bytes} bytes  →  New: {new_bytes} bytes")
            try:
                answer = (
                    self.console.prompt("Approve? [y]es / [n]ot now / [c]ancel task: ")
                    .strip()
                    .lower()
                )
            except EOFError:
                self.console.line(
                    self.console.palette.dim(f"Detached; task remains waiting ({task_id})")
                )
                return False
            if answer in {"y", "yes"}:
                self._request(
                    "POST",
                    f"/task/{task_id}/confirm",
                    json={"action_id": action["action_id"]},
                )
                self.console.line(self.console.palette.green("✓ Approved exact overwrite"))
                return True
            if answer in {"c", "cancel"}:
                self._request("POST", f"/task/{task_id}/cancel")
                return True
            self.console.line(
                self.console.palette.dim(f"Detached; task remains waiting ({task_id})")
            )
            return False

        question = task.get("result") or "The agent needs more information."
        self.console.line(self.console.palette.yellow("Nous needs your input"))
        self.console.line(f"  {question}")
        try:
            answer = self.console.prompt("› ").strip()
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
        self.console.line()
        if status == "completed":
            self.console.line(self.console.palette.bold("Nous"))
        elif status == "cancelled":
            self.console.line(self.console.palette.dim("Cancelled"))
        elif status == "expired":
            self.console.line(self.console.palette.red("Deadline expired"))
        else:
            self.console.line(self.console.palette.red("Failed"))
        if task.get("result"):
            result = task["result"]
            try:
                parsed = json.loads(result)
            except (json.JSONDecodeError, TypeError):
                parsed = None
            if isinstance(parsed, dict) and parsed.get("reason"):
                self.console.line(str(parsed["reason"]))
                completed = parsed.get("completed_steps") or []
                if completed:
                    self.console.line(f"Completed before stop: {', '.join(completed)}")
            else:
                self.console.line(str(result))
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
                    {
                        "queued": "Waiting for worker…",
                        "planning": "Planning…",
                        "running": "Agent is working…",
                        "waiting_for_tool": "Tool is running…",
                        "paused": "Paused",
                    }.get(status, "Waiting…")
                )
                self.sleep_fn(self.poll_interval)
        except KeyboardInterrupt:
            self.console.clear_transient()
            self.console.line()
            try:
                answer = (
                    self.console.prompt(f"Task {task_id} is still durable. [c]ancel / [d]etach: ")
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


def shell_help(console: Console) -> None:
    console.line("Commands")
    console.line("  /new                start a fresh conversation")
    console.line("  /tasks              list recent tasks")
    console.line("  /watch TASK_ID      attach to a task")
    console.line("  /cancel TASK_ID     cancel a task")
    console.line("  /help               show this help")
    console.line("  /quit               exit; durable tasks keep running")


def run_shell(
    ui: AgentUI,
    *,
    session_id: str | None = None,
) -> None:
    console = ui.console
    console.line(f"{console.palette.bold('nous')} {console.palette.dim('· personal agent')}")
    console.line(console.palette.dim(f"Workspace · {ui.workspace}"))
    console.line(console.palette.dim("Type a request. /help for commands."))
    shell_session_id = session_id
    while True:
        try:
            goal = console.prompt("\n› ").strip()
        except (EOFError, KeyboardInterrupt):
            console.line()
            return
        if not goal:
            continue
        if goal in {"/quit", "/exit"}:
            return
        if goal == "/help":
            shell_help(console)
            continue
        if goal == "/new":
            try:
                shell_session_id = ui.create_session()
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
            if not tasks_response:
                console.line(console.palette.dim("No tasks yet."))
                continue
            console.line(console.palette.bold("Recent tasks"))
            for task in reversed(tasks_response[-10:]):
                glyph = {
                    "completed": "✓",
                    "failed": "×",
                    "cancelled": "–",
                    "expired": "×",
                }.get(task["status"], "●")
                console.line(f"  {glyph} {_truncate(task['goal'], 72)}")
                console.line(console.palette.dim(f"    {task['task_id']} · {task['status']}"))
            continue
        command, separator, argument = goal.partition(" ")
        if command == "/watch" and separator and argument.strip():
            ui.watch(argument.strip())
            continue
        if command == "/cancel" and separator and argument.strip():
            ui._request("POST", f"/task/{argument.strip()}/cancel")
            console.line(console.palette.dim("Cancellation requested."))
            continue
        if goal.startswith("/"):
            console.line(console.palette.yellow("Unknown command. /help lists commands."))
            continue
        try:
            if shell_session_id is None:
                shell_session_id = ui.create_session()
            task_id = ui.create(goal, session_id=shell_session_id)
            ui.watch(task_id)
        except RuntimeError as error:
            console.line(console.palette.red(f"Error: {error}"))
