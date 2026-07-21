"""Claude-Code-grade shell polish: banner, /status, /clear, tab completion,
arrow-key confirmations, fallback numbered prompts, and tool-call rendering."""

from __future__ import annotations

import io
import os
import pty
import sys
import termios

import httpx
import pytest

from harness.cli.agent_ui import AgentUI, Console, run_shell
from harness.cli.history import slash_completer

readline = pytest.importorskip("readline")


@pytest.fixture(autouse=True)
def _clean_history():
    readline.clear_history()
    yield
    readline.clear_history()


def _response(request: httpx.Request, value: object, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=value, request=request)


def _completed_task():
    return {
        "task_id": "task_deadbeef",
        "goal": "Update the release notes",
        "status": "completed",
        "session_id": None,
        "plan_id": None,
        "pending_action_id": None,
        "checkpoint_id": None,
        "budgets": {},
        "spent": {"steps": 3, "tool_calls": 1},
        "result": "Release notes updated.",
        "deadline_at": "2099-01-01T00:00:00Z",
        "created_at": "2026-07-13T00:00:00Z",
        "updated_at": "2026-07-13T00:00:01Z",
        "version": 3,
    }


def _detail(task, *, actions=None):
    return {
        "task": task,
        "plan": None,
        "steps": [],
        "actions": actions or [],
        "memory_retrieval": None,
        "checkpoint": None,
    }


def _shell(inputs, handler, *, meta=None):
    output = io.StringIO()
    feed = iter(inputs)
    console = Console(output=output, input_fn=lambda _prompt: next(feed), color=False)
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test")
    ui = AgentUI(
        client,
        console=console,
        workspace="/workspace",
        poll_interval=0.01,
        sleep_fn=lambda _s: None,
        meta=meta or {"version": "0.1.0", "model": "local", "endpoint": "127.0.0.1:8321"},
    )
    return ui, output, client


def test_slash_completer_completes_commands_only_at_line_start():
    commands = ("/help", "/new", "/status", "/tasks")
    complete = slash_completer(commands, buffer_fn=lambda: "/st")
    assert complete("/st", 0) == "/status "
    assert complete("/st", 1) is None
    complete = slash_completer(commands, buffer_fn=lambda: "/")
    assert [complete("/", i) for i in range(4)] == ["/help ", "/new ", "/status ", "/tasks "]
    complete = slash_completer(commands, buffer_fn=lambda: "summarise /st")
    assert complete("/st", 0) is None
    complete = slash_completer(commands, buffer_fn=lambda: "/watch task")
    assert complete("task", 0) is None


def test_banner_shows_identity_version_model_and_connection():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return _response(request, {"status": "ok"})
        return _response(request, [])

    ui, output, client = _shell(["/quit"], handler)
    with client:
        run_shell(ui)
    rendered = output.getvalue()
    assert "Nous" in rendered
    assert "v0.1.0" in rendered
    assert "local" in rendered
    assert "Workspace" in rendered
    assert "● connected" in rendered
    assert "↑↓ history" in rendered


def test_banner_flags_unreachable_service():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    ui, output, client = _shell(["/quit"], handler)
    with client:
        run_shell(ui)
    assert "○ unreachable" in output.getvalue()


def test_status_command_reports_endpoint_model_session_and_tasks():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return _response(request, {"status": "ok"})
        if request.url.path == "/tasks":
            return _response(
                request,
                [_completed_task(), {**_completed_task(), "status": "running"}],
            )
        return _response(request, {"session_id": "sess_feedface"})

    ui, output, client = _shell(["/status", "/quit"], handler)
    with client:
        run_shell(ui)
    rendered = output.getvalue()
    assert "Status" in rendered
    assert "127.0.0.1:8321" in rendered
    assert "local" in rendered
    assert "/workspace" in rendered
    assert "1 active" in rendered


def test_clear_command_clears_screen_and_redraws_banner():
    def handler(request: httpx.Request) -> httpx.Response:
        return _response(request, {"status": "ok"})

    ui, output, client = _shell(["/clear", "/quit"], handler)
    with client:
        run_shell(ui)
    rendered = output.getvalue()
    assert "\033[2J\033[H" in rendered
    assert rendered.count("Nous") >= 2


class _TTYBuffer(io.StringIO):
    def isatty(self) -> bool:
        return True


def _confirmation_fixture(answer_sequence, *, menu_keys=None):
    action = {
        "action_id": "action_deadbeef",
        "task_id": "task_deadbeef",
        "step_id": "step_deadbeef",
        "tool_id": "write_file",
        "arguments": {"path": "RELEASE.md", "content": "new"},
        "arguments_hash": "abc123",
        "idempotency_key": "key",
        "intent_hash": "intent",
        "prior_state": {"exists": True, "content": "old", "sha256": "old"},
        "status": "pending",
        "receipt": None,
        "requires_confirmation": True,
        "confirmed_at": None,
        "created_at": "2026-07-13T00:00:00Z",
        "updated_at": "2026-07-13T00:00:00Z",
    }
    waiting_task = {**_completed_task(), "status": "waiting_for_user"}
    waiting_task["pending_action_id"] = "action_deadbeef"
    waiting_task["result"] = None
    waiting = _detail(waiting_task, actions=[action])
    completed = _detail(
        _completed_task(),
        actions=[{**action, "status": "completed", "confirmed_at": "now"}],
    )
    calls: list[tuple[str, str]] = []
    get_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_count
        calls.append((request.method, request.url.path))
        if request.method == "POST":
            return _response(request, {**action, "confirmed_at": "now"})
        get_count += 1
        return _response(request, waiting if get_count == 1 else completed)

    output = _TTYBuffer() if menu_keys is not None else io.StringIO()
    feed = iter(answer_sequence)
    key_feed = iter(menu_keys or [])
    console = Console(
        output=output,
        input_fn=lambda _prompt: next(feed),
        menu_input_fn=(lambda: next(key_feed)) if menu_keys is not None else None,
        color=False,
    )
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test")
    ui = AgentUI(
        client,
        console=console,
        workspace="/workspace",
        poll_interval=0.01,
        sleep_fn=lambda _s: None,
    )
    return ui, output, client, calls


def test_confirmation_lists_numbered_options_and_accepts_a_number():
    ui, output, client, calls = _confirmation_fixture(["1"])
    with client:
        result = ui.watch("task_deadbeef")
    rendered = output.getvalue()
    assert result["task"]["status"] == "completed"
    assert "1. Yes, run it" in rendered
    assert "2. No, keep it waiting" in rendered
    assert "3. Cancel the task" in rendered
    assert ("POST", "/task/task_deadbeef/confirm") in calls


def test_confirmation_number_two_detaches_without_confirming():
    ui, output, client, calls = _confirmation_fixture(["2"])
    with client:
        result = ui.watch("task_deadbeef")
    assert result is None
    assert ("POST", "/task/task_deadbeef/confirm") not in calls


def test_confirmation_arrow_up_from_safe_default_approves():
    ui, output, client, calls = _confirmation_fixture([], menu_keys=["\x1b[A", "\r"])
    with client:
        result = ui.watch("task_deadbeef")
    rendered = output.getvalue()
    assert result["task"]["status"] == "completed"
    assert "↑/↓ select" in rendered
    assert ("POST", "/task/task_deadbeef/confirm") in calls


def test_confirmation_enter_keeps_safe_default_waiting():
    ui, _output, client, calls = _confirmation_fixture([], menu_keys=["\r"])
    with client:
        result = ui.watch("task_deadbeef")
    assert result is None
    assert ("POST", "/task/task_deadbeef/confirm") not in calls


def test_confirmation_arrow_down_selects_cancel():
    ui, _output, client, calls = _confirmation_fixture([], menu_keys=["\x1b[B", "\r"])
    with client:
        result = ui.watch("task_deadbeef")
    assert result["task"]["status"] == "completed"
    assert ("POST", "/task/task_deadbeef/cancel") in calls


def test_arrow_menu_reads_a_real_terminal_and_restores_its_mode(monkeypatch):
    master_fd, slave_fd = pty.openpty()
    terminal_input = os.fdopen(slave_fd, "r", encoding="utf-8")
    original_mode = termios.tcgetattr(slave_fd)
    try:
        monkeypatch.setattr(sys, "stdin", terminal_input)
        os.write(master_fd, b"\x1b[A\r")
        console = Console(output=_TTYBuffer(), color=False)
        assert console.choose(("Yes", "No", "Cancel"), selected=1) == 0
        assert termios.tcgetattr(slave_fd) == original_mode
    finally:
        terminal_input.close()
        os.close(master_fd)


def test_completed_tool_call_renders_two_tier_receipt():
    ui, output, client, _calls = _confirmation_fixture(["1"])
    with client:
        ui.watch("task_deadbeef")
    rendered = output.getvalue()
    assert "⏺ Write RELEASE.md" in rendered
    assert "⎿ Done" in rendered


def test_terminal_answer_is_prefixed_like_a_reply():
    def handler(request: httpx.Request) -> httpx.Response:
        return _response(request, _detail(_completed_task()))

    output = io.StringIO()
    console = Console(output=output, color=False)
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test")
    with client:
        AgentUI(
            client,
            console=console,
            workspace="/workspace",
            poll_interval=0.01,
            sleep_fn=lambda _s: None,
        ).watch("task_deadbeef")
    rendered = output.getvalue()
    assert "⏺ Release notes updated." in rendered
    assert "Done · 3 decisions · 1 tool call" in rendered


def test_failed_action_renders_reason_under_receipt():
    action = {
        "action_id": "action_deadbeef",
        "task_id": "task_deadbeef",
        "step_id": "step_deadbeef",
        "tool_id": "web_search",
        "arguments": {"query": "x"},
        "arguments_hash": "abc",
        "idempotency_key": "key",
        "intent_hash": None,
        "prior_state": None,
        "status": "failed",
        "receipt": {"ok": False, "error": "credential unavailable"},
        "requires_confirmation": False,
        "confirmed_at": None,
        "created_at": "2026-07-13T00:00:00Z",
        "updated_at": "2026-07-13T00:00:00Z",
    }
    failed_task = {**_completed_task(), "status": "failed", "result": None}
    responses = iter([_detail(failed_task, actions=[action])])

    def handler(request: httpx.Request) -> httpx.Response:
        return _response(request, next(responses))

    output = io.StringIO()
    console = Console(output=output, color=False)
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test")
    with client:
        AgentUI(
            client,
            console=console,
            workspace="/workspace",
            poll_interval=0.01,
            sleep_fn=lambda _s: None,
        ).watch("task_deadbeef")
    rendered = output.getvalue()
    assert "⏺ Search the web" in rendered
    assert "⎿ credential unavailable" in rendered


def test_help_lists_new_commands():
    def handler(request: httpx.Request) -> httpx.Response:
        return _response(request, {"status": "ok"})

    ui, output, client = _shell(["/help", "/quit"], handler)
    with client:
        run_shell(ui)
    rendered = output.getvalue()
    for command in ("/status", "/clear", "/new", "/tasks", "/watch", "/cancel", "/quit"):
        assert command in rendered
