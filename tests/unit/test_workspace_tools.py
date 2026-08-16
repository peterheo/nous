"""Reading and finding inside the workspace (invariant 14).

Two gaps the production record made visible. `read_file` had no way to read
part of a file, and its own ceiling (`_MAX_READ_BYTES`, 1 MB) was five times
the spec's `output_limit_bytes` (200 kB), so a file in between was read whole
and then flattened by `cap_output` into a `{"preview": …}` prefix — truncated,
unparseable, and with no way to ask for the rest. And nothing found a file by
*name*: `search_files` required a content pattern, so "where is the config
file" was unanswerable unless you already knew a string inside it.

Pure module: real files under `tmp_path`, no gateway, no database.
"""

from __future__ import annotations

import pytest

from harness.tools import builtin
from harness.tools.registry import ToolInputError


@pytest.fixture
def workspace(tmp_path):
    (tmp_path / "notes.txt").write_text("".join(f"line {n}\n" for n in range(1, 21)))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "config.toml").write_text("[server]\nport = 8321\n")
    (tmp_path / "src" / "main.py").write_text("import os\n")
    return tmp_path


def test_a_partial_read_says_where_to_resume(workspace):
    """A window into a file is only useful if the next window is requestable.

    `next_start_line` is the whole point: `truncated: true` alone tells the
    model it saw part of something and gives it no way to see the rest, which
    is the CLAUDE.md trap about a flag that turns "I saw part of the window"
    into a confident wrong answer.
    """
    window = builtin.read_file(workspace, {"path": "notes.txt", "start_line": 5, "max_lines": 3})

    assert window["content"] == "line 5\nline 6\nline 7\n"
    assert window["start_line"] == 5
    assert window["line_count"] == 3
    assert window["total_lines"] == 20
    assert window["next_start_line"] == 8, "the caller must be able to ask for the next window"

    rest = builtin.read_file(
        workspace, {"path": "notes.txt", "start_line": window["next_start_line"], "max_lines": 100}
    )
    assert rest["content"].startswith("line 8\n")
    assert "next_start_line" not in rest, "the last window must not invite a call returning nothing"


def test_reading_the_whole_file_is_still_the_default(workspace):
    """The arguments are additive: a call that passes neither reads everything."""
    whole = builtin.read_file(workspace, {"path": "notes.txt"})

    assert whole["content"].startswith("line 1\n")
    assert whole["line_count"] == whole["total_lines"] == 20
    assert "next_start_line" not in whole


def test_a_window_past_the_end_reports_the_length_rather_than_failing(workspace):
    """The caller guessed too far; the length is what corrects the guess."""
    window = builtin.read_file(workspace, {"path": "notes.txt", "start_line": 99})

    assert window["content"] == ""
    assert window["line_count"] == 0
    assert window["total_lines"] == 20


@pytest.mark.parametrize("arguments", [{"start_line": 0}, {"start_line": -3}, {"max_lines": 0}])
def test_a_nonsense_window_is_named_not_silently_reinterpreted(workspace, arguments):
    """The schema subset in `registry.validate` has no `minimum`, so the bound
    is the handler's to enforce. Clamping instead would answer a question the
    caller did not ask."""
    with pytest.raises(ToolInputError) as raised:
        builtin.read_file(workspace, {"path": "notes.txt", **arguments})

    assert raised.value.reason == "invalid_line_range"


def test_a_search_without_a_pattern_finds_files_by_name(workspace):
    """Finding a file must not require already knowing what is inside it."""
    found = builtin.search_files(workspace, {"glob": "*.toml"})

    assert found["paths"] == ["src/config.toml"]
    assert "matches" not in found, "a name search returns paths, not line hits"


def test_a_search_with_a_pattern_still_returns_line_matches(workspace):
    """The content search is unchanged; the pattern just stopped being required."""
    found = builtin.search_files(workspace, {"pattern": "port", "glob": "*.toml"})

    assert found["matches"] == [{"path": "src/config.toml", "line": 2, "text": "port = 8321"}]
    assert "paths" not in found
