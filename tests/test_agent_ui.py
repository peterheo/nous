from __future__ import annotations

import io
import json

import httpx
import pytest

from harness.cli.agent_ui import (
    AgentUI,
    Console,
    Palette,
    _action_label,
    _age,
    _answer_lines,
    _pulse_text,
    run_shell,
)


def _task(
    status: str,
    *,
    result: str | None = None,
    pending_action_id: str | None = None,
    plan_id: str | None = "plan_deadbeef",
):
    return {
        "task_id": "task_deadbeef",
        "goal": "Update the release notes",
        "status": status,
        "session_id": None,
        "plan_id": plan_id,
        "pending_action_id": pending_action_id,
        "checkpoint_id": "ckpt_deadbeef",
        "budgets": {"max_steps": 20, "max_tool_calls": 30},
        "spent": {"steps": 3, "tool_calls": 1},
        "result": result,
        "deadline_at": "2099-01-01T00:00:00Z",
        "created_at": "2026-07-13T00:00:00Z",
        "updated_at": "2026-07-13T00:00:01Z",
        "version": 3,
    }


def _detail(task, *, actions=None, step_status="active"):
    return {
        "task": task,
        "plan": {
            "plan_id": "plan_deadbeef",
            "task_id": "task_deadbeef",
            "version": 1,
            "created_at": "2026-07-13T00:00:00Z",
        }
        if task["plan_id"]
        else None,
        "steps": [
            {
                "step_id": "step_deadbeef",
                "plan_id": "plan_deadbeef",
                "seq": 1,
                "description": "Write concise release notes",
                "tools": ["write_file"],
                "status": step_status,
                "completion_criteria": [],
            }
        ]
        if task["plan_id"]
        else [],
        "actions": actions or [],
        "memory_retrieval": None,
        "checkpoint": None,
    }


def _response(request: httpx.Request, value: object, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=value, request=request)


def test_watch_renders_plan_and_handles_exact_overwrite_confirmation_without_contents():
    secret_old = "old private release text"
    secret_new = "new private release text"
    action = {
        "action_id": "action_deadbeef",
        "task_id": "task_deadbeef",
        "step_id": "step_deadbeef",
        "tool_id": "write_file",
        "arguments": {"path": "RELEASE.md", "content": secret_new},
        "arguments_hash": "abc123",
        "idempotency_key": "key",
        "intent_hash": "intent",
        "prior_state": {"exists": True, "content": secret_old, "sha256": "old"},
        "status": "pending",
        "receipt": None,
        "requires_confirmation": True,
        "confirmed_at": None,
        "created_at": "2026-07-13T00:00:00Z",
        "updated_at": "2026-07-13T00:00:00Z",
    }
    waiting = _detail(
        _task("waiting_for_user", pending_action_id="action_deadbeef"), actions=[action]
    )
    completed_action = {**action, "status": "completed", "confirmed_at": "now"}
    completed = _detail(
        _task("completed", result="Release notes updated.", pending_action_id=None),
        actions=[completed_action],
        step_status="completed",
    )
    calls: list[tuple[str, str, object]] = []
    get_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_count
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.method == "POST":
            return _response(request, completed_action)
        get_count += 1
        return _response(request, waiting if get_count == 1 else completed)

    output = io.StringIO()
    console = Console(output=output, input_fn=lambda _prompt: "y", color=False)
    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        result = AgentUI(
            client,
            console=console,
            workspace="/workspace",
            poll_interval=0.01,
            sleep_fn=lambda _seconds: None,
        ).watch("task_deadbeef")

    rendered = output.getvalue()
    assert result["task"]["status"] == "completed"
    assert ("POST", "/task/task_deadbeef/confirm", {"action_id": "action_deadbeef"}) in calls
    assert "Plan" in rendered
    assert "Write RELEASE.md" in rendered
    assert "╭─ Overwrite confirmation required" in rendered
    assert "File      RELEASE.md" in rendered
    assert "Release notes updated." in rendered
    assert "Done · 3 decisions · 1 tool call" in rendered
    assert secret_old not in rendered
    assert secret_new not in rendered


def test_watch_renders_external_confirmation_from_durable_disclosure():
    action = {
        "action_id": "action_external",
        "task_id": "task_deadbeef",
        "step_id": "step_deadbeef",
        "tool_id": "create_reminder",
        "arguments": {"title": "Dentist", "remind_at": "tomorrow"},
        "arguments_hash": "args_hash",
        "disclosure_hash": "disclosure_hash",
        "idempotency_key": "key",
        "intent_hash": None,
        "prior_state": None,
        "status": "pending",
        "receipt": None,
        "requires_confirmation": True,
        "confirmed_at": None,
        "created_at": "2026-07-15T00:00:00Z",
        "updated_at": "2026-07-15T00:00:00Z",
    }
    waiting = _detail(
        _task("waiting_for_user", pending_action_id="action_external"), actions=[action]
    )
    waiting["external_calls"] = [
        {
            "action_id": "action_external",
            "provider": "Reminder Provider",
            "host": "reminders.example.com",
            "data_categories": ["reminder title", "reminder time"],
        }
    ]
    completed = _detail(_task("completed", result="Reminder created."), step_status="completed")
    calls: list[tuple[str, str, object]] = []
    get_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_count
        calls.append(
            (
                request.method,
                request.url.path,
                json.loads(request.content) if request.content else None,
            )
        )
        if request.method == "POST":
            return _response(request, {**action, "confirmed_at": "now"})
        get_count += 1
        return _response(request, waiting if get_count == 1 else completed)

    output = io.StringIO()
    console = Console(output=output, input_fn=lambda _prompt: "y", color=False)
    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        AgentUI(client, console=console, workspace="/workspace", sleep_fn=lambda _s: None).watch(
            "task_deadbeef"
        )

    rendered = output.getvalue()
    assert "External action confirmation required" in rendered
    assert "Reminder Provider" in rendered
    assert "reminders.example.com" in rendered
    assert "reminder title, reminder time" in rendered
    assert "Dentist" not in rendered
    assert ("POST", "/task/task_deadbeef/confirm", {"action_id": "action_external"}) in calls


def test_watch_answers_agent_question_and_continues():
    waiting = _detail(_task("waiting_for_user", result="Which format?"))
    completed = _detail(_task("completed", result="Used Markdown."), step_status="completed")
    replies: list[object] = []
    get_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_count
        if request.method == "POST":
            replies.append(json.loads(request.content))
            return _response(request, _task("running"))
        get_count += 1
        return _response(request, waiting if get_count == 1 else completed)

    output = io.StringIO()
    console = Console(output=output, input_fn=lambda _prompt: "Markdown", color=False)
    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        AgentUI(
            client,
            console=console,
            workspace="/workspace",
            sleep_fn=lambda _seconds: None,
        ).watch("task_deadbeef")

    assert replies == [{"answer": "Markdown"}]
    assert "Which format?" in output.getvalue()
    assert "Used Markdown." in output.getvalue()


def test_keyboard_interrupt_offers_safe_cancel_instead_of_losing_task():
    running = _detail(_task("running"))
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return _response(request, running)

    def interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    output = io.StringIO()
    console = Console(output=output, input_fn=lambda _prompt: "c", color=False)
    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        AgentUI(
            client,
            console=console,
            workspace="/workspace",
            sleep_fn=interrupt,
        ).watch("task_deadbeef")

    assert ("POST", "/task/task_deadbeef/cancel") in calls
    assert "Cancellation requested" in output.getvalue()


def test_shell_lists_tasks_and_exits_without_creating_one():
    inputs = iter(["/tasks", "/quit"])
    output = io.StringIO()
    console = Console(output=output, input_fn=lambda _prompt: next(inputs), color=False)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/task-session":
            return _response(request, {"session_id": "sess_shell"})
        if request.url.path == "/health":
            return _response(request, {"status": "ok"})
        assert request.method == "GET" and request.url.path == "/tasks"
        return _response(request, [_task("completed", result="done")])

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        ui = AgentUI(client, console=console, workspace="/workspace")
        run_shell(ui)

    rendered = output.getvalue()
    assert "Nous" in rendered
    assert "╭" in rendered and "╰" in rendered
    assert "Workspace" in rendered
    assert "Type a request" in rendered
    assert "Recent tasks" in rendered
    assert "✓ Update the release notes" in rendered
    assert "task_deadbeef · completed" in rendered


def test_shell_reuses_generated_session_and_renders_memory_admission():
    inputs = iter(
        ["What is the weather for my area?", "Use that result for tomorrow too.", "/quit"]
    )
    output = io.StringIO()
    console = Console(output=output, input_fn=lambda _prompt: next(inputs), color=False)
    calls: list[tuple[str, str, object]] = []
    completed = _detail(_task("completed", result="Weather found."), step_status="completed")
    completed["memory_retrieval"] = {
        "status": "completed",
        "candidate_memory_ids": ["mem_home", "mem_other"],
        "admitted_memory_ids": ["mem_home"],
        "rejected_memory_ids": ["mem_other"],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.url.path == "/task-session":
            return _response(request, {"session_id": "sess_shell"})
        if request.method == "POST" and request.url.path == "/task":
            return _response(request, _task("queued"))
        return _response(request, completed)

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        run_shell(AgentUI(client, console=console, workspace="/workspace"))

    session_calls = [call for call in calls if call[1] == "/task-session"]
    created = [call for call in calls if call[1] == "/task"]
    assert len(session_calls) == 1
    assert len(created) == 2
    assert all(call[2]["session_id"] == "sess_shell" for call in created)
    assert "Memory · 1 relevant fact" in output.getvalue()
    assert "1 rejected" not in output.getvalue()


def test_shell_new_starts_a_fresh_conversation_session():
    inputs = iter(["First request", "/new", "Second request", "/quit"])
    output = io.StringIO()
    console = Console(output=output, input_fn=lambda _prompt: next(inputs), color=False)
    calls: list[tuple[str, str, object]] = []
    sessions = iter(["sess_first", "sess_second"])
    completed = _detail(_task("completed", result="Done."), step_status="completed")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.url.path == "/task-session":
            return _response(request, {"session_id": next(sessions)})
        if request.method == "POST" and request.url.path == "/task":
            return _response(request, _task("queued"))
        return _response(request, completed)

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        run_shell(AgentUI(client, console=console, workspace="/workspace"))

    created = [call for call in calls if call[1] == "/task"]
    assert [call[2]["session_id"] for call in created] == ["sess_first", "sess_second"]
    assert "New conversation started" in output.getvalue()


def test_action_labels_are_human_readable_without_exposing_external_arguments():
    assert _action_label({"tool_id": "get_current_time", "arguments": {"zone": "UTC"}}) == (
        "Check current UTC time"
    )
    assert (
        _action_label({"tool_id": "add_duration", "arguments": {"amount": 3, "unit": "minutes"}})
        == "Add 3 minutes"
    )
    assert (
        _action_label({"tool_id": "add_duration", "arguments": {"amount": 1, "unit": "minutes"}})
        == "Add 1 minute"
    )
    assert (
        _action_label({"tool_id": "web_search", "arguments": {"query": "private search terms"}})
        == "Search the web"
    )
    assert (
        _action_label({"tool_id": "create_reminder", "arguments": {"title": "Private title"}})
        == "Create reminder"
    )


class _TTYBuffer(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_interactive_transient_statuses_do_not_fill_the_conversation_transcript():
    output = _TTYBuffer()
    console = Console(output=output, color=False)
    with httpx.Client(base_url="http://test") as client:
        ui = AgentUI(client, console=console, workspace="/workspace")
        ui._render_status(None, _detail(_task("queued")))
        ui._render_status(None, _detail(_task("planning")))
        ui._render_status(None, _detail(_task("running")))

    assert output.getvalue() == ""


def test_terminal_answer_renders_markdown_without_raw_markers():
    result = (
        "## Summary\n"
        "**Key** point about the release.\n"
        "- item one\n"
        "- item two with a much longer tail that should wrap cleanly under its bullet marker\n"
        "```\ncode line stays verbatim\n```"
    )
    completed = _detail(_task("completed", result=result), step_status="completed")

    def handler(request: httpx.Request) -> httpx.Response:
        return _response(request, completed)

    output = io.StringIO()
    console = Console(output=output, color=False)
    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        AgentUI(client, console=console, workspace="/workspace", sleep_fn=lambda _s: None).watch(
            "task_deadbeef"
        )

    rendered = output.getvalue()
    assert "Summary" in rendered
    assert "##" not in rendered
    assert "**" not in rendered
    assert "Key point about the release." in rendered
    assert "• item one" in rendered
    assert "code line stays verbatim" in rendered


def test_answer_lines_wrap_bullets_with_hanging_indent():
    palette = Palette(False)
    lines = _answer_lines("- " + "word " * 30, width=40, palette=palette)
    assert lines[0].startswith("• ")
    assert all(line.startswith("  ") for line in lines[1:])
    assert len(lines) > 1


def test_pulse_text_includes_elapsed_hint_and_active_step():
    detail = _detail(_task("running"))
    text = _pulse_text(Palette(False), "running", detail, 12.7)
    assert "Working" in text
    assert "Write concise release notes" in text
    assert "12s" in text
    assert "ctrl-c to detach" in text
    queued = _pulse_text(Palette(False), "queued", detail, 0.4)
    assert queued.startswith("Queued")
    assert "Write concise release notes" not in queued


def test_pulse_text_never_exceeds_one_terminal_row():
    detail = _detail(_task("running"))
    detail["steps"][0]["description"] = "An extremely long active step description " * 4
    for width in (100, 80, 60, 40, 24):
        text = _pulse_text(Palette(False), "running", detail, 3725.0, width)
        assert len(text) <= width - 2, f"width {width}: {len(text)} visible chars"
        assert "……" not in text
    narrow = _pulse_text(Palette(False), "running", detail, 3725.0, 40)
    assert "Working" in narrow


def test_pulse_truncates_overflowing_text_to_a_single_row(monkeypatch):
    monkeypatch.setenv("COLUMNS", "40")
    monkeypatch.setenv("LINES", "24")
    output = _TTYBuffer()
    console = Console(output=output, color=False)
    console.pulse("x" * 200)
    written = output.getvalue()
    payload = written.rsplit("\033[2K", 1)[-1]
    assert len(payload) <= 40


def test_age_is_compact_and_safe_on_bad_input():
    from datetime import UTC, datetime

    now = datetime(2026, 7, 17, 12, 0, 0, tzinfo=UTC)
    assert _age("2026-07-17T11:59:30Z", now=now) == "just now"
    assert _age("2026-07-17T11:15:00Z", now=now) == "45m ago"
    assert _age("2026-07-17T03:00:00Z", now=now) == "9h ago"
    assert _age("2026-07-13T00:00:00Z", now=now) == "4d ago"
    assert _age(None, now=now) == ""
    assert _age("not-a-timestamp", now=now) == ""


def test_shell_ctrl_c_once_warns_and_twice_quits():
    state = {"calls": 0}

    def interrupting_input(_prompt: str) -> str:
        state["calls"] += 1
        raise KeyboardInterrupt

    output = io.StringIO()
    console = Console(output=output, input_fn=interrupting_input, color=False)
    with httpx.Client(base_url="http://test") as client:
        run_shell(AgentUI(client, console=console, workspace="/workspace"))

    assert state["calls"] == 2
    assert "Press ctrl-c again to quit" in output.getvalue()


def test_connection_failure_has_actionable_message():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    output = io.StringIO()
    console = Console(output=output, color=False)
    with httpx.Client(
        transport=httpx.MockTransport(handler), base_url="http://127.0.0.1:8321"
    ) as client:
        ui = AgentUI(client, console=console, workspace="/workspace")
        with pytest.raises(RuntimeError, match="Cannot reach Nous at http://127.0.0.1:8321"):
            ui.create("Hello")
