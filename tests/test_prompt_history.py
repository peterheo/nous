"""Up/down-arrow command history for the interactive CLIs.

Recorded prompts land in readline history exactly once and persist across
sessions; gate prompts (y/n confirmations, detach) never do.
"""

from __future__ import annotations

import io
import stat

import pytest

from harness.cli.agent_ui import Console
from harness.cli.history import PromptHistory, readline_safe_prompt

readline = pytest.importorskip("readline")


@pytest.fixture(autouse=True)
def _clean_history():
    readline.clear_history()
    yield
    readline.clear_history()


def _history_lines() -> list[str]:
    length = readline.get_current_history_length()
    return [readline.get_history_item(index) for index in range(1, length + 1)]


def test_safe_prompt_wraps_ansi_runs_only():
    prompt = "\n\033[36m❯\033[0m "
    assert readline_safe_prompt(prompt) == "\n\001\033[36m\002❯\001\033[0m\002 "
    assert readline_safe_prompt("plain> ") == "plain> "


def test_recorded_lines_append_and_collapse_consecutive_duplicates(tmp_path):
    history = PromptHistory(tmp_path / "history")
    history.load()
    for line in ["first goal", "first goal", "second goal", "first goal"]:
        history.reconcile(history.length(), line, record=True)
    assert _history_lines() == ["first goal", "second goal", "first goal"]


def test_blank_and_unrecorded_lines_never_enter_history(tmp_path):
    history = PromptHistory(tmp_path / "history")
    history.load()
    history.reconcile(history.length(), "real goal", record=True)
    history.reconcile(history.length(), "   ", record=True)
    history.reconcile(history.length(), "y", record=False)
    assert _history_lines() == ["real goal"]


def test_unrecorded_line_auto_added_by_readline_is_removed(tmp_path):
    history = PromptHistory(tmp_path / "history")
    history.load()
    before = history.length()
    readline.add_history("y")  # what GNU readline does on its own at a tty
    history.reconcile(before, "y", record=False)
    assert _history_lines() == []


def test_history_persists_across_sessions_with_owner_only_file(tmp_path):
    path = tmp_path / "history"
    first = PromptHistory(path)
    first.load()
    first.reconcile(first.length(), "durable goal", record=True)
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600

    readline.clear_history()
    second = PromptHistory(path)
    second.load()
    assert _history_lines() == ["durable goal"]


def test_history_capped_at_limit(tmp_path):
    path = tmp_path / "history"
    history = PromptHistory(path, limit=3)
    history.load()
    for index in range(5):
        history.reconcile(history.length(), f"goal {index}", record=True)
    readline.clear_history()
    PromptHistory(path, limit=3).load()
    assert _history_lines() == ["goal 2", "goal 3", "goal 4"]


def test_console_prompt_records_by_default_and_skips_gate_prompts(tmp_path):
    history = PromptHistory(tmp_path / "history")
    answers = iter(["build the report", "y"])
    console = Console(
        output=io.StringIO(),
        input_fn=lambda _prompt: next(answers),
        color=False,
        history=history,
    )
    assert console.prompt("❯ ") == "build the report"
    assert console.prompt("❯ ", record=False) == "y"
    assert _history_lines() == ["build the report"]


def test_console_without_history_still_prompts():
    console = Console(output=io.StringIO(), input_fn=lambda _prompt: "hello", color=False)
    assert console.prompt("❯ ") == "hello"
    assert _history_lines() == []


def test_watch_confirmation_answer_stays_out_of_history(tmp_path):
    import httpx

    from harness.cli.agent_ui import AgentUI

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
    task = {
        "task_id": "task_deadbeef",
        "goal": "Update the release notes",
        "status": "waiting_for_user",
        "session_id": None,
        "plan_id": None,
        "pending_action_id": "action_deadbeef",
        "checkpoint_id": None,
        "budgets": {},
        "spent": {"steps": 1, "tool_calls": 1},
        "result": None,
        "deadline_at": "2099-01-01T00:00:00Z",
        "created_at": "2026-07-13T00:00:00Z",
        "updated_at": "2026-07-13T00:00:01Z",
        "version": 1,
    }
    waiting = {
        "task": task,
        "plan": None,
        "steps": [],
        "actions": [action],
        "memory_retrieval": None,
        "checkpoint": None,
    }
    completed = {
        **waiting,
        "task": {**task, "status": "completed", "pending_action_id": None, "result": "Done."},
        "actions": [{**action, "status": "completed", "confirmed_at": "now"}],
    }
    get_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_count
        if request.method == "POST":
            return httpx.Response(200, json={**action, "confirmed_at": "now"}, request=request)
        get_count += 1
        return httpx.Response(200, json=waiting if get_count == 1 else completed, request=request)

    console = Console(
        output=io.StringIO(),
        input_fn=lambda _prompt: "y",
        color=False,
        history=PromptHistory(tmp_path / "history"),
    )
    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        result = AgentUI(
            client,
            console=console,
            workspace="/workspace",
            poll_interval=0.01,
            sleep_fn=lambda _seconds: None,
        ).watch("task_deadbeef")

    assert result["task"]["status"] == "completed"
    assert _history_lines() == []
