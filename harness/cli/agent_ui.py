"""Terminal UI for durable agent tasks: rendering lives in `console.py`, this
module owns the task-watching state machine and the interactive shell loop."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import httpx

from harness.cli import repo
from harness.cli.console import (
    BannerFacts,
    Console,
    ThemeToken,
    action_label,
    age,
    answer_lines,
    banner,
    count,
    error_detail,
    frame,
    pulse_text,
    step_glyph,
    truncate,
)
from harness.cli.history import install_completer
from harness.cli.tips import random_tip
from harness.store.feedback import CATEGORIES as FEEDBACK_CATEGORIES
from harness.store.feedback import TARGET_KINDS as FEEDBACK_TARGET_KINDS

TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "expired"})

Verbosity = Literal["full", "compact", "quiet"]
VERBOSITY_MODES: tuple[Verbosity, ...] = ("full", "compact", "quiet")
VERBOSITY_DESCRIPTIONS: dict[Verbosity, str] = {
    "full": "every step and tool call",
    "compact": "step transitions only",
    "quiet": "the final result only",
}
SESSION_PAGE = 10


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
        # Shell-owned view state, not task state: what the renderer chooses to
        # show, never what the loop polls, tracks, or commits.
        self.verbosity: Verbosity = "full"
        self._suppressed_action_ids: set[str] = set()

    def health(self) -> tuple[dict[str, Any] | None, float]:
        started = time.monotonic()
        try:
            response = self.client.get("/health", timeout=2.0)
            elapsed_ms = (time.monotonic() - started) * 1000
            if response.status_code != 200:
                return None, elapsed_ms
            return response.json(), elapsed_ms
        except httpx.HTTPError:
            return None, (time.monotonic() - started) * 1000

    def banner_facts(self) -> BannerFacts:
        branch = repo.head_state(self.workspace)
        try:
            response = self.client.get("/overview", timeout=1.5)
            if response.status_code != 200:
                return BannerFacts(branch=branch)
            payload = response.json()
            return BannerFacts(
                tools_builtin=payload["tools"]["builtin"],
                tools_external=payload["tools"]["external"],
                memory_facts=payload["memory"]["facts"],
                core_tokens=payload["memory"]["core_tokens"],
                core_budget_tokens=payload["memory"]["core_budget_tokens"],
                active_tasks=payload["tasks"]["active"],
                total_tasks=payload["tasks"]["total"],
                branch=branch,
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            return BannerFacts(branch=branch)

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self.client.request(method, path, **kwargs)
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as error:
            raise RuntimeError(error_detail(error.response)) from error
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
        self.console.line(self.console.palette.paint("muted", f"task {task_id}"))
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
        self.console.header("Plan")
        for step in steps:
            status = step.get("status", "pending")
            glyph = step_glyph(status)
            description = truncate(step.get("description", ""), 88)
            if status == "completed":
                line = self.console.palette.paint("step_done", f"  {glyph} {description}")
            elif status == "active":
                line = self.console.palette.paint("step_active", f"  {glyph} {description}")
            else:
                line = self.console.palette.paint("step_pending", f"  {glyph} {description}")
            self.console.line(line)

    def _render_step_changes(self, previous: dict[str, Any], detail: dict[str, Any]) -> None:
        prior = {step["step_id"]: step for step in previous.get("steps") or []}
        for step in detail.get("steps") or []:
            old = prior.get(step["step_id"])
            if old is None or old.get("status") == step.get("status"):
                continue
            glyph = step_glyph(step["status"])
            description = truncate(step["description"], 88)
            if step["status"] == "completed":
                self.console.line(
                    self.console.palette.paint("step_done", f"  {glyph} {description}")
                )
            elif step["status"] == "active":
                self.console.line(
                    self.console.palette.paint("step_active", f"  {glyph} {description}")
                )

    def _render_action(self, action: dict[str, Any], *, seen_pending: bool) -> None:
        """Two-tier rendering: `⏺ label` when a call starts, `  ⎿ outcome` when it settles."""
        status = action.get("status")
        palette = self.console.palette
        label = action_label(action)
        if status == "pending":
            self.console.line(f"  {palette.paint('accent', '⏺')} {label}")
            return
        if not seen_pending:
            token: ThemeToken = "success" if status == "completed" else "danger"
            glyph = palette.paint(token, "⏺")
            self.console.line(f"  {glyph} {label}")
        if status == "completed":
            self.console.line(f"    {palette.paint('muted', '⎿ Done')}")
        elif status == "cancelled":
            self.console.line(f"    {palette.paint('muted', '⎿ Cancelled')}")
        else:
            receipt = action.get("receipt") or {}
            reason = truncate(receipt.get("error") or status, 60)
            self.console.line(f"    {palette.paint('danger', f'⎿ {reason}')}")

    def _render_actions(self, previous: dict[str, Any] | None, detail: dict[str, Any]) -> None:
        prior = {action["action_id"]: action for action in (previous or {}).get("actions") or []}
        for action in detail.get("actions") or []:
            old = prior.get(action["action_id"])
            if old is not None and old.get("status") == action.get("status"):
                continue
            if self.verbosity == "full":
                self._render_action(
                    action,
                    seen_pending=old is not None and old.get("status") == "pending",
                )
            else:
                # Change-detection still runs; only the display half is
                # suppressed. The set dedupes the pending->settled pair so one
                # action counts once, no matter how many renders it spans.
                self._suppressed_action_ids.add(action["action_id"])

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
            self.console.line(f"{self.console.palette.paint('accent', '●')} {labels[status]}")

    def _render_memory(self, previous: dict[str, Any] | None, detail: dict[str, Any]) -> None:
        current = detail.get("memory_retrieval")
        if current is None or current == (previous or {}).get("memory_retrieval"):
            return
        if current.get("status") == "degraded":
            reason = current.get("reason", "error")
            self.console.warning(f"Memory unavailable · {reason}")
            return
        admitted = len(current.get("admitted_memory_ids") or [])
        if admitted:
            label = count(admitted, "relevant fact")
            self.console.line(self.console.palette.paint("muted", f"  Memory · {label}"))

    def render(self, detail: dict[str, Any]) -> None:
        previous = self._previous
        if self.verbosity != "quiet":
            self._render_status(previous, detail)
        if self.verbosity == "full":
            self._render_memory(previous, detail)
        if self.verbosity != "quiet":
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
        console.line(f"  {console.palette.paint('emphasis', 'Do you want to proceed?')}")
        try:
            choice = console.choose(
                ("Yes, run it", "No, keep it waiting", "Cancel the task"),
                selected=1,
            )
            if choice is None:
                console.line(f"  {console.palette.paint('accent', '1.')} Yes, run it")
                console.line(f"  {console.palette.paint('muted', '2.')} No, keep it waiting")
                console.line(f"  {console.palette.paint('muted', '3.')} Cancel the task")
                answer = (
                    console.prompt(f"{console.palette.paint('accent', '❯')} ", record=False)
                    .strip()
                    .lower()
                )
            else:
                answer = str(choice + 1)
        except EOFError:
            console.line(
                console.palette.paint("muted", f"Detached; task remains waiting ({task_id})")
            )
            return False
        if answer in {"1", "y", "yes"}:
            self._request(
                "POST",
                f"/task/{task_id}/confirm",
                json={"action_id": action["action_id"]},
            )
            console.success("Approved exact action")
            return True
        if answer in {"3", "c", "cancel"}:
            self._request("POST", f"/task/{task_id}/cancel")
            return True
        console.line(console.palette.paint("muted", f"Detached; task remains waiting ({task_id})"))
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
                frame(
                    self.console,
                    "External action confirmation required",
                    [
                        f"Action    {action_label(action)}",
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
            frame(
                self.console,
                "Overwrite confirmation required",
                [
                    f"File      {path}",
                    f"Existing  {old_bytes} bytes → New {new_bytes} bytes",
                ],
            )
            return self._confirm_prompt(task_id, action)

        question = task.get("result") or "The agent needs more information."
        self.console.warning("Nous needs your input")
        for line in answer_lines(str(question), self.console.width - 4, self.console.palette):
            self.console.line(f"  {line}")
        try:
            answer = self.console.prompt(f"{self.console.palette.paint('accent', '❯')} ").strip()
        except EOFError:
            self.console.line(self.console.palette.paint("muted", f"Detached ({task_id})"))
            return False
        if not answer:
            self.console.line(
                self.console.palette.paint("muted", f"Detached; task remains waiting ({task_id})")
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
            self.console.line(palette.paint("muted", "Cancelled"))
        elif status == "expired":
            self.console.error("Deadline expired")
        elif status != "completed":
            self.console.error("Failed")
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
                lines = answer_lines(str(result), self.console.width - 2, palette)
            for index, line in enumerate(lines):
                if index == 0 and status == "completed":
                    self.console.line(f"{palette.paint('accent', '⏺')} {line}")
                elif status == "completed":
                    self.console.line(f"  {line}")
                else:
                    self.console.line(line)
        if self._suppressed_action_ids:
            self.console.line(
                palette.paint(
                    "muted",
                    f"⋯ {count(len(self._suppressed_action_ids), 'tool action')} hidden"
                    " · /verbose full to show",
                )
            )
        spent = task.get("spent") or {}
        decisions = int(spent.get("steps", 0))
        tool_calls = int(spent.get("tool_calls", 0))
        summary = (
            f"{count(decisions, 'decision')} · {count(tool_calls, 'tool call')} · {elapsed:.1f}s"
        )
        prefix = "✓ Done · " if status == "completed" else f"{task['task_id']} · "
        self.console.line(self.console.palette.paint("muted", prefix + summary))

    def watch(self, task_id: str) -> dict[str, Any] | None:
        self._previous = None
        self._handled_wait = None
        self._suppressed_action_ids = set()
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
                    pulse_text(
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
                self.console.line(self.console.palette.paint("muted", "Cancellation requested."))
            else:
                self.console.line(self.console.palette.paint("muted", f"Detached ({task_id})"))
            return None


SHELL_COMMANDS = (
    "/new",
    "/tasks",
    "/status",
    "/clear",
    "/watch",
    "/cancel",
    "/wrong",
    "/verbose",
    "/sessions",
    "/resume",
    "/help",
    "/quit",
)


def _set_verbosity(ui: AgentUI, argument: str) -> None:
    console = ui.console
    if not argument:
        mode = VERBOSITY_MODES[(VERBOSITY_MODES.index(ui.verbosity) + 1) % len(VERBOSITY_MODES)]
    elif argument in VERBOSITY_MODES:
        mode = argument  # type: ignore[assignment]
    else:
        console.warning("Verbosity is full, compact, or quiet.")
        return
    ui.verbosity = mode
    console.info(f"Verbosity {mode} · {VERBOSITY_DESCRIPTIONS[mode]}")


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
            return ui.console.palette.paint(
                "danger", f"Target must be {'|'.join(FEEDBACK_TARGET_KINDS)} followed by ':id'."
            )
        target_kind, target_id, note = kind, identifier, rest
        head, _, rest = note.partition(" ")
    category = "wrong_answer"
    if head in FEEDBACK_CATEGORIES:
        category, note = head, rest
    note = note.strip()
    if target_id is None:
        return ui.console.palette.paint(
            "warning", "No task yet. Name one: /wrong task:<id> <what to fix>"
        )
    if not note:
        return ui.console.palette.paint(
            "warning", f"Say what was wrong: /wrong {category} <what to fix>"
        )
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
        return ui.console.palette.paint("danger", f"Could not file that: {error}")
    return ui.console.palette.paint(
        "success", f"✓ Filed {response.json()['feedback_id']} · {category}"
    )


def shell_help(console: Console) -> None:
    console.header("Commands")
    entries = (
        ("/new", "start a fresh conversation"),
        ("/tasks", "list recent tasks"),
        ("/status", "connection, model, and session info"),
        ("/clear", "clear the screen"),
        ("/watch <task-id>", "attach to a task"),
        ("/cancel <task-id>", "cancel a task"),
        ("/wrong <note>", "mark the last task wrong, for the fix list"),
        ("/verbose [mode]", "cycle detail: full, compact, quiet"),
        ("/sessions", "list recent conversations"),
        ("/resume <n>", "switch to one of them"),
        ("/help", "show this help"),
        ("/quit", "exit; durable tasks keep running"),
    )
    for command, description in entries:
        rendered_command = console.palette.paint("accent", command.ljust(18))
        rendered_description = console.palette.paint("muted", description)
        console.line(f"  {rendered_command}{rendered_description}")
    console.line()
    console.line(
        console.palette.paint(
            "muted", "  ↑↓ command history · tab completes commands · ctrl-c interrupts"
        )
    )


def _status_connection(
    ui: AgentUI, session_id: str | None, health: dict[str, Any] | None, latency_ms: float
) -> None:
    console = ui.console
    endpoint = ui.meta.get("endpoint") or str(ui.client.base_url)
    if health is not None:
        api = f"● connected · {endpoint} · {latency_ms:.0f} ms"
        token: ThemeToken = "success"
    else:
        api = f"○ unreachable · {endpoint}"
        token = "danger"
    rows = [
        ("API", console.palette.paint(token, api)),
        ("Model", ui.meta.get("model", "unknown")),
        ("Version", ui.meta.get("version", "unknown")),
        ("Workspace", str(ui.workspace)),
    ]
    branch = repo.head_state(ui.workspace)
    if branch is not None:
        rows.append(("Branch", branch))
    rows.append(("Session", session_id or "none yet (starts with your first request)"))
    rows.append(("Verbosity", ui.verbosity))
    console.header("Connection")
    for label, value in rows:
        console.line(f"  {console.palette.paint('muted', label.ljust(10))}{value}")


def _status_health(console: Console, health: dict[str, Any] | None) -> None:
    console.header("Health")
    if health is None:
        console.error("Health unavailable · the API did not answer")
        return
    worker = health.get("worker") or {}
    alive = bool(worker.get("alive"))
    stalled_for = worker.get("seconds_since_last_iteration")
    known = isinstance(stalled_for, int | float)
    stalled = known and stalled_for > 60
    if not alive:
        console.error(f"{'Worker'.ljust(10)}not running")
    elif stalled:
        console.error(
            f"{'Worker'.ljust(10)}alive but stalled · {stalled_for:.0f} s since last iteration"
        )
    else:
        detail = f"last iteration {stalled_for:.1f} s ago" if known else "last iteration unknown"
        console.success(f"{'Worker'.ljust(10)}alive · {detail}")

    jobs = health.get("jobs") or {}
    queued, running, dead_actionable = (
        jobs.get("queued", 0),
        jobs.get("running", 0),
        jobs.get("dead_actionable", 0),
    )
    jobs_text = f"{queued} queued · {running} running · {dead_actionable} needing attention"
    if dead_actionable:
        console.error(f"{'Jobs'.ljust(10)}{jobs_text}")
    else:
        console.success(f"{'Jobs'.ljust(10)}{jobs_text}")

    if "llm" in health:
        if health["llm"].get("last_call_ok"):
            console.success(f"{'Model'.ljust(10)}last call ok")
        else:
            console.error(f"{'Model'.ljust(10)}last call failed")

    if "code" in health:
        if health["code"].get("sandbox"):
            console.success(f"{'Sandbox'.ljust(10)}ready")
        else:
            console.error(
                f"{'Sandbox'.ljust(10)}unavailable"
                " — the container is missing the security_opt relaxations"
            )


def _status_memory_and_tools(console: Console, overview: dict[str, Any] | None) -> None:
    console.header("Memory and tools")
    if overview is None:
        console.warning("Overview unavailable")
        return
    memory = overview["memory"]
    tools = overview["tools"]
    console.line(f"  {console.palette.paint('muted', 'Facts'.ljust(10))}{memory['facts']} current")
    console.line(
        f"  {console.palette.paint('muted', 'Core'.ljust(10))}"
        f"{memory['core_tokens']} / {memory['core_budget_tokens']} tokens"
    )
    if memory.get("core_pending_review"):
        console.line(
            f"  {console.palette.paint('muted', 'Review'.ljust(10))}1 core revision awaiting you"
        )
    console.line(
        f"  {console.palette.paint('muted', 'Tools'.ljust(10))}"
        f"{tools['builtin']} builtin · {tools['external']} external"
    )


def _status_tasks(console: Console, tasks: list[dict[str, Any]]) -> None:
    console.header("Tasks")
    active_tasks = [
        task
        for task in tasks
        if isinstance(task, dict) and task.get("status") not in TERMINAL_STATUSES
    ]
    console.line(
        f"  {console.palette.paint('muted', 'Active'.ljust(10))}"
        f"{len(active_tasks)} of {len(tasks)} recent"
    )
    if not active_tasks:
        console.line(console.palette.paint("muted", "  Nothing running"))
        return
    for task in active_tasks[:5]:
        marker = console.palette.paint("accent", "●")
        goal = truncate(task.get("goal", ""), 60)
        console.line(f"  {marker} {task.get('task_id')}  {task.get('status')} · {goal}")


def _shell_status(ui: AgentUI, session_id: str | None) -> None:
    console = ui.console
    health, latency_ms = ui.health()
    try:
        overview = ui._request("GET", "/overview").json()
    except RuntimeError:
        overview = None
    try:
        tasks = ui._request("GET", "/tasks").json()
    except RuntimeError:
        tasks = []
    _status_connection(ui, session_id, health, latency_ms)
    _status_health(console, health)
    _status_memory_and_tools(console, overview)
    _status_tasks(console, tasks)


def _render_recent_tasks(console: Console, tasks: list[dict[str, Any]]) -> None:
    if not tasks:
        console.line(console.palette.paint("muted", "No tasks yet."))
        return
    console.header("Recent tasks")
    glyphs = {
        "completed": console.palette.paint("success", "✓"),
        "failed": console.palette.paint("danger", "×"),
        "cancelled": console.palette.paint("muted", "–"),
        "expired": console.palette.paint("danger", "×"),
    }
    for task in reversed(tasks[-10:]):
        glyph = glyphs.get(task["status"], console.palette.paint("accent", "●"))
        console.line(f"  {glyph} {truncate(task['goal'], 72)}")
        age_text = age(task.get("created_at"))
        detail = " · ".join(part for part in (task["task_id"], task["status"], age_text) if part)
        console.line(console.palette.paint("muted", f"    {detail}"))


def _fetch_sessions(ui: AgentUI) -> list[dict[str, Any]] | None:
    try:
        return ui._request("GET", "/sessions", params={"limit": SESSION_PAGE}).json()
    except RuntimeError as error:
        ui.console.error(f"Could not list conversations: {error}")
        return None


def _render_sessions(
    console: Console, entries: list[dict[str, Any]], current_id: str | None
) -> None:
    console.header("Sessions")
    if not entries:
        console.line(console.palette.paint("muted", "No conversations yet."))
        return
    for index, entry in enumerate(entries, start=1):
        title = entry.get("title") or ""
        title_plain = "(untitled)" if not title else truncate(title, 52)
        is_current = entry.get("session_id") == current_id
        age_text = age(entry.get("updated_at"))
        suffix = " · current" if is_current else ""
        pad = " " * max(1, 54 - len(title_plain))
        if is_current:
            row = console.palette.paint(
                "accent", f"  {index:>2}  {title_plain}{pad}{age_text}{suffix}"
            )
        else:
            title_text = console.palette.paint("muted", title_plain) if not title else title_plain
            row = f"  {index:>2}  {title_text}{pad}{console.palette.paint('muted', age_text)}"
        console.line(row)
        console.line(console.palette.paint("muted", f"       {entry.get('session_id')}"))
    console.line(console.palette.paint("muted", "  /resume <number> switches conversation"))


def _resume_session(ui: AgentUI, argument: str, current_id: str | None) -> str | None:
    console = ui.console
    if not argument:
        console.warning("Name a conversation: /resume <number> or /resume <session-id>")
        return None
    entries = _fetch_sessions(ui)
    if entries is None:
        return None
    if argument.isdigit():
        index = int(argument) - 1
        if not (0 <= index < len(entries)):
            console.error(f"There are {len(entries)} conversations; pick 1–{len(entries)}.")
            return None
        entry = entries[index]
    else:
        entry = next((item for item in entries if item.get("session_id") == argument), None)
        if entry is None:
            console.error("No conversation with that id in the recent list.")
            return None
    session_id = str(entry["session_id"])
    if session_id == current_id:
        console.info("Already in that conversation.")
        return session_id
    console.success(f"Resumed · {entry.get('title') or session_id}")
    return session_id


def run_shell(
    ui: AgentUI,
    *,
    session_id: str | None = None,
) -> None:
    console = ui.console
    install_completer(SHELL_COMMANDS)
    startup_health, _ = ui.health()
    banner(
        console,
        ui.workspace,
        meta=ui.meta,
        connected=startup_health is not None,
        tip=random_tip(),
        facts=ui.banner_facts(),
    )
    shell_session_id = session_id
    last_task_id: str | None = None
    interrupted = False
    while True:
        try:
            goal = console.prompt(f"\n{console.palette.paint('accent', '❯')} ").strip()
        except EOFError:
            console.line()
            return
        except KeyboardInterrupt:
            if interrupted:
                console.line()
                return
            interrupted = True
            console.line(console.palette.paint("muted", "\nPress ctrl-c again to quit"))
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
                console.success("New conversation started")
            except RuntimeError as error:
                console.error(f"Could not start a new conversation: {error}")
            continue
        if goal == "/tasks":
            try:
                tasks_response = ui._request("GET", "/tasks").json()
            except RuntimeError as error:
                console.error(f"Could not list tasks: {error}")
                continue
            _render_recent_tasks(console, tasks_response)
            continue
        if goal == "/status":
            _shell_status(ui, shell_session_id)
            continue
        if goal == "/clear":
            console.output.write("\033[2J\033[H")
            console.output.flush()
            clear_health, _ = ui.health()
            banner(
                console,
                ui.workspace,
                meta=ui.meta,
                connected=clear_health is not None,
                facts=ui.banner_facts(),
            )
            continue
        if goal == "/sessions":
            entries = _fetch_sessions(ui)
            if entries is not None:
                _render_sessions(console, entries, shell_session_id)
            continue
        command, separator, argument = goal.partition(" ")
        if command == "/watch" and separator and argument.strip():
            ui.watch(argument.strip())
            continue
        if command == "/cancel" and separator and argument.strip():
            ui._request("POST", f"/task/{argument.strip()}/cancel")
            console.line(console.palette.paint("muted", "Cancellation requested."))
            continue
        if command == "/wrong":
            console.line(_file_task_feedback(ui, argument.strip(), last_task_id))
            continue
        if command == "/verbose":
            _set_verbosity(ui, argument.strip())
            continue
        if command == "/resume":
            shell_session_id = _resume_session(ui, argument.strip(), shell_session_id) or (
                shell_session_id
            )
            continue
        if goal.startswith("/"):
            console.warning("Unknown command. /help lists commands.")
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
                        console.palette.paint(
                            "muted", "↩ continuing your last conversation · /new starts fresh"
                        )
                    )
            task_id = ui.create(goal, session_id=shell_session_id)
            last_task_id = task_id
            ui.watch(task_id)
        except RuntimeError as error:
            console.error(f"Error: {error}")
