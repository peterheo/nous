"""CLI colour has one source of truth: the `Theme` token set, the legacy
`Palette` aliases, the five output helpers, tips, and the banner tip line."""

from __future__ import annotations

import io
import random
import re
from dataclasses import fields
from typing import get_args

from harness.cli.agent_ui import SHELL_COMMANDS
from harness.cli.console import Console, Palette, Theme, ThemeToken, banner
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
