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
from harness.tools.files import reset_read_cache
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


def test_grep_files_finds_what_a_substring_cannot(workspace):
    """search_files' pattern is literal text; grep_files compiles a regex, so
    it can find what no fixed substring expresses."""
    found = builtin.grep_files(workspace, {"pattern": r"port\s*=\s*\d+", "glob": "*.toml"})

    assert found["matches"] == [{"path": "src/config.toml", "line": 2, "text": "port = 8321"}]
    assert found["files_matched"] == 1


def test_grep_files_an_uncompilable_pattern_is_named_not_raised_raw(workspace):
    """A `re.error` message echoes the pattern, so the reason is closed and
    the message discarded (tests/unit/CLAUDE.md invariant 13)."""
    with pytest.raises(ToolInputError) as raised:
        builtin.grep_files(workspace, {"pattern": "["})

    assert raised.value.reason == "invalid_regex"


def test_grep_files_context_lines_returns_neighbours_and_clips_at_the_head(workspace):
    found = builtin.grep_files(
        workspace, {"pattern": "server", "glob": "*.toml", "context_lines": 2}
    )

    assert found["matches"][0]["before"] == []
    assert found["matches"][0]["after"] == ["port = 8321"]


def test_grep_files_does_not_search_git(workspace):
    """A registered project root is a git checkout; `.git` alone would exhaust
    the scan budget on packfiles before a source file is read."""
    git_dir = workspace / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text("port = 9999\n")

    found = builtin.grep_files(workspace, {"pattern": "port"})

    assert all(match["path"] != ".git/config" for match in found["matches"])


def test_grep_files_max_matches_truncates_and_says_so(workspace):
    found = builtin.grep_files(workspace, {"pattern": "line", "max_matches": 2})

    assert len(found["matches"]) == 2
    assert found["truncated"] is True


# ---------------------------------------------------------------------------
# Read cache: an unchanged full read comes back compact
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_read_cache():
    reset_read_cache()
    yield
    reset_read_cache()


def test_a_second_full_read_of_an_unchanged_file_comes_back_compact(workspace):
    first = builtin.read_file(workspace, {"path": "notes.txt"})
    assert "content" in first

    second = builtin.read_file(workspace, {"path": "notes.txt"})

    assert second == {
        "status": "file_unchanged",
        "path": "notes.txt",
        "message": (
            "File has not changed since your last read. Contents are the same as "
            "previously returned."
        ),
    }


def test_a_write_between_reads_is_seen_not_masked_by_the_cache(workspace):
    builtin.read_file(workspace, {"path": "notes.txt"})
    (workspace / "notes.txt").write_text("changed\n")

    second = builtin.read_file(workspace, {"path": "notes.txt"})

    assert second["content"] == "changed\n"


def test_a_windowed_read_is_never_cached_or_treated_as_a_cache_hit(workspace):
    """Only a full read (no start_line/max_lines) is cacheable — a window says
    nothing about whether the rest of the file also stayed the same."""
    builtin.read_file(workspace, {"path": "notes.txt", "start_line": 1, "max_lines": 3})

    full = builtin.read_file(workspace, {"path": "notes.txt"})

    assert "content" in full, "a prior windowed read must not produce a false cache hit"


def test_reset_read_cache_clears_every_entry(workspace):
    builtin.read_file(workspace, {"path": "notes.txt"})
    reset_read_cache()

    second = builtin.read_file(workspace, {"path": "notes.txt"})

    assert "content" in second


# ---------------------------------------------------------------------------
# list_directory: sort="modified" and the default unchanged
# ---------------------------------------------------------------------------


def test_list_directory_default_sort_is_alphabetical_and_unchanged(workspace):
    listed = builtin.list_directory(workspace, {"path": "."})

    names = [entry["name"] for entry in listed["entries"]]
    assert names == sorted(names, key=str.lower)
    assert "modified_at" not in listed["entries"][0]


def test_list_directory_modified_sort_puts_recent_files_first_by_mtime(workspace):
    import os
    import time

    old = workspace / "old.txt"
    old.write_text("old\n")
    recent = workspace / "recent.txt"
    recent.write_text("recent\n")
    long_ago = time.time() - 2 * 86_400
    os.utime(old, (long_ago, long_ago))

    listed = builtin.list_directory(workspace, {"path": ".", "sort": "modified"})

    names = [entry["name"] for entry in listed["entries"]]
    assert names.index("recent.txt") < names.index("old.txt")
    recent_entry = next(entry for entry in listed["entries"] if entry["name"] == "recent.txt")
    assert "modified_at" in recent_entry
