"""CLI colour has one source of truth: the `Theme` token set, the legacy
`Palette` aliases, the five output helpers, tips, and the banner tip line —
plus the banner's optional facts, the git-state reader behind them, and the
shell's verbosity modes (invariant 16)."""

from __future__ import annotations

import io
import random
import re
from dataclasses import fields
from pathlib import Path
from typing import get_args

import httpx

from harness.cli.agent_ui import SHELL_COMMANDS, AgentUI, _set_verbosity
from harness.cli.console import BannerFacts, Console, Palette, Theme, ThemeToken, banner
from harness.cli.repo import head_state
from harness.cli.tips import TIPS, random_tip

_CODE = re.compile(r"^\d+(;\d+)*$")


def test_theme_tokens_match_the_literal() -> None:
    assert set(get_args(ThemeToken)) == {field.name for field in fields(Theme)}
    for field in fields(Theme):
        assert _CODE.match(getattr(Theme(), field.name))


def test_legacy_palette_aliases_map_to_tokens() -> None:
    pairs = (
        ("bold", "emphasis"),
        ("dim", "muted"),
        ("cyan", "accent"),
        ("green", "success"),
        ("yellow", "warning"),
        ("red", "danger"),
    )
    enabled = Palette(enabled=True)
    for alias, token in pairs:
        assert getattr(enabled, alias)("x") == enabled.paint(token, "x")
    disabled = Palette(enabled=False)
    for alias, _token in pairs:
        assert getattr(disabled, alias)("x") == "x"
    assert disabled.paint("accent", "x") == "x"


def test_output_helpers_prefix_and_colour() -> None:
    stream = io.StringIO()
    console = Console(output=stream, color=True)
    console.info("x")
    console.success("x")
    console.warning("x")
    console.error("x")
    console.header("x")
    assert stream.getvalue() == (
        "\033[34m◆ x\033[0m\n"
        "\033[32m✓ x\033[0m\n"
        "\033[33m⚠ x\033[0m\n"
        "\033[31m✗ x\033[0m\n"
        "\n"
        "\033[1;36m◆ x\033[0m\n"
    )


def test_tips_are_one_liners_naming_real_commands() -> None:
    assert TIPS
    for tip in TIPS:
        assert "\n" not in tip
        assert len(tip) <= 110
        for match in re.findall(r"(?<!\w)/[a-z]+", tip):
            assert match in SHELL_COMMANDS
    first = random_tip(rng=random.Random(0))
    second = random_tip(rng=random.Random(0))
    assert first == second
    assert first in TIPS


def test_banner_shows_a_tip_only_when_given() -> None:
    from pathlib import Path

    stream = io.StringIO()
    console = Console(output=stream, color=False)
    banner(console, Path("/tmp/ws"), tip="x")
    assert "Tip · x" in stream.getvalue()

    stream = io.StringIO()
    console = Console(output=stream, color=False)
    banner(console, Path("/tmp/ws"))
    assert "Tip ·" not in stream.getvalue()


def test_banner_renders_only_the_facts_it_was_given() -> None:
    stream = io.StringIO()
    console = Console(output=stream, color=False)
    facts = BannerFacts(
        tools_builtin=9,
        tools_external=3,
        memory_facts=412,
        core_tokens=380,
        core_budget_tokens=1500,
        active_tasks=2,
        total_tasks=18,
        branch="main",
    )
    banner(console, Path("/tmp/ws"), facts=facts)
    output = stream.getvalue()
    assert "Branch" in output and "main" in output
    assert "Tools" in output and "9 builtin · 3 external" in output
    assert "Memory" in output and "412 facts · core 380/1500 tok" in output
    assert "Tasks" in output and "2 active · 18 recent" in output

    plain_stream = io.StringIO()
    banner(Console(output=plain_stream, color=False), Path("/tmp/ws"))
    none_stream = io.StringIO()
    banner(Console(output=none_stream, color=False), Path("/tmp/ws"), facts=None)
    assert plain_stream.getvalue() == none_stream.getvalue()


def test_head_state_reads_the_git_ref_without_a_subprocess(tmp_path: Path) -> None:
    branch_repo = tmp_path / "branch"
    (branch_repo / ".git").mkdir(parents=True)
    (branch_repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    assert head_state(branch_repo) == "main"

    detached_repo = tmp_path / "detached"
    (detached_repo / ".git").mkdir(parents=True)
    sha = "a" * 40
    (detached_repo / ".git" / "HEAD").write_text(f"{sha}\n")
    assert head_state(detached_repo) == f"detached at {sha[:7]}"

    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()
    assert head_state(not_a_repo) is None


def _fabricated_ui(stream: io.StringIO) -> AgentUI:
    console = Console(output=stream, color=False)
    client = httpx.Client(base_url="http://test")
    return AgentUI(client, console=console, workspace="/tmp/ws")


_TASK_ACTIVE_PLAN = {
    "task": {"task_id": "t1", "status": "running", "plan_id": "p1", "spent": {}},
    "steps": [{"step_id": "s1", "status": "active", "description": "Step one"}],
    "actions": [
        {"action_id": "a1", "status": "pending", "tool_id": "read_file", "arguments": {}},
        {"action_id": "a2", "status": "pending", "tool_id": "read_file", "arguments": {}},
    ],
}
_TASK_SETTLED_PLAN = {
    "task": {"task_id": "t1", "status": "running", "plan_id": "p1", "spent": {}},
    "steps": [{"step_id": "s1", "status": "completed", "description": "Step one"}],
    "actions": [
        {"action_id": "a1", "status": "completed", "tool_id": "read_file", "arguments": {}},
        {"action_id": "a2", "status": "completed", "tool_id": "read_file", "arguments": {}},
    ],
}


def test_quiet_and_compact_hide_actions_but_count_them() -> None:
    compact_stream = io.StringIO()
    compact_ui = _fabricated_ui(compact_stream)
    compact_ui.verbosity = "compact"
    compact_ui.render(_TASK_ACTIVE_PLAN)
    compact_ui.render(_TASK_SETTLED_PLAN)
    compact_output = compact_stream.getvalue()
    assert "⏺" not in compact_output
    assert "Step one" in compact_output
    compact_ui._render_terminal(_TASK_SETTLED_PLAN, 1.0)
    assert "⋯ 2 tool actions hidden · /verbose full to show" in compact_stream.getvalue()

    quiet_stream = io.StringIO()
    quiet_ui = _fabricated_ui(quiet_stream)
    quiet_ui.verbosity = "quiet"
    quiet_ui.render(_TASK_ACTIVE_PLAN)
    quiet_ui.render(_TASK_SETTLED_PLAN)
    quiet_output = quiet_stream.getvalue()
    assert "⏺" not in quiet_output
    assert "Step one" not in quiet_output


def test_verbose_cycles_and_rejects_unknown_modes() -> None:
    stream = io.StringIO()
    ui = _fabricated_ui(stream)
    assert ui.verbosity == "full"
    _set_verbosity(ui, "")
    assert ui.verbosity == "compact"
    _set_verbosity(ui, "")
    assert ui.verbosity == "quiet"
    _set_verbosity(ui, "")
    assert ui.verbosity == "full"
    _set_verbosity(ui, "quiet")
    assert ui.verbosity == "quiet"
    before = len(stream.getvalue())
    _set_verbosity(ui, "bogus")
    assert ui.verbosity == "quiet"
    assert "Verbosity is full, compact, or quiet." in stream.getvalue()[before:]
