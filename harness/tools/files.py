"""The four read-only workspace tools. Registration and their schemas live in
`builtin.py`; these are the callables it registers."""

from __future__ import annotations

import fnmatch
import itertools
import os
import re
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harness.tools.registry import ToolInputError, check_cancelled

_MAX_READ_BYTES = 1_000_000
# Under the 200 kB `output_limit_bytes` a read is registered with, so a large
# file comes back as a resumable window rather than as a truncated preview.
_MAX_READ_SLICE_BYTES = 150_000
_MAX_SEARCH_PATHS = 10_000
_MAX_SEARCH_FILE_BYTES = 1_000_000
_MAX_SEARCH_TOTAL_BYTES = 5_000_000
_MAX_SEARCH_MATCHES = 1_000
_MAX_MATCH_TEXT = 4_000
_MAX_DIRECTORY_ENTRIES = 2_000
_MAX_GREP_MATCHES = 200
_MAX_GREP_CONTEXT_LINES = 5
# `grep_files` only: a registered project root is a git checkout, and `.git`
# alone exhausts `_MAX_SEARCH_TOTAL_BYTES` on packfiles before a single source
# file is read. `search_files` keeps its current, unfiltered walk.
_UNSEARCHED_DIRECTORIES: frozenset[str] = frozenset(
    {".git", "__pycache__", "node_modules", ".venv"}
)
# `list_directory(sort="modified")`: a file touched within this window sorts
# by recency; everything older sorts alphabetically after it.
_RECENCY_THRESHOLD_S = 86_400

# Per-task read cache: workspace-resolved absolute path -> (mtime, size) as of
# the last full read. Module-level and reset by `reset_read_cache()` at task
# start (invariant 5.3: the cache is per-task, never per-session, and never
# survives a task boundary). Only a full read (no `start_line`/`max_lines`
# window) is ever recorded or checked — a windowed read tells the caller
# nothing about whether the rest of the file also stayed the same.
_read_cache: dict[str, tuple[float, int]] = {}


def _is_full_read(arguments: dict[str, Any]) -> bool:
    return arguments.get("start_line", 1) == 1 and arguments.get("max_lines") is None


def _cache_key(workspace: Path, relative: str) -> str:
    return str((workspace / relative).resolve())


def _check_unchanged(workspace: Path, arguments: dict[str, Any]) -> dict[str, object] | None:
    """A compact "unchanged" result if this exact full read was already cached.

    Never raises: an `OSError` on `stat` — including a since-deleted file —
    just means "no cache hit", and `read_file`'s own checks report the fault
    from there.
    """
    if not _is_full_read(arguments):
        return None
    key = _cache_key(workspace, arguments["path"])
    cached = _read_cache.get(key)
    if cached is None:
        return None
    try:
        stat = (workspace / arguments["path"]).stat()
    except OSError:
        return None
    if (stat.st_mtime, stat.st_size) != cached:
        return None
    return {
        "status": "file_unchanged",
        "path": arguments["path"],
        "message": (
            "File has not changed since your last read. Contents are the same as "
            "previously returned."
        ),
    }


def _record_read(workspace: Path, arguments: dict[str, Any]) -> None:
    if not _is_full_read(arguments):
        return
    try:
        stat = (workspace / arguments["path"]).stat()
    except OSError:
        return
    _read_cache[_cache_key(workspace, arguments["path"])] = (stat.st_mtime, stat.st_size)


def reset_read_cache() -> None:
    """Clear the per-task read cache. Called at task start."""
    _read_cache.clear()


def _walk_workspace_files(
    workspace: Path, *, subtree: Path, skip_directories: frozenset[str]
) -> Iterator[tuple[Path, str]]:
    """Yield (absolute_path, workspace_relative_posix) for every filename
    under `subtree`, in sorted walk order, with symlinked directories pruned
    and `skip_directories` excluded.

    Neither glob matching nor file-symlink skipping happens here — each
    caller applies both itself, so its own `_MAX_SEARCH_PATHS` counter counts
    exactly what `search_files` counted before this generator was factored
    out of it: every filename considered, before the glob test. This never
    raises for truncation; a caller stops pulling once its own ceiling is
    reached.
    """
    for root, directories, filenames in os.walk(subtree, followlinks=False):
        check_cancelled()
        directories[:] = sorted(
            name for name in directories if not (Path(root) / name).is_symlink()
        )
        if skip_directories:
            directories[:] = [name for name in directories if name not in skip_directories]
        filenames.sort()
        for name in filenames:
            check_cancelled()
            path = Path(root) / name
            yield path, path.relative_to(workspace).as_posix()


def read_file(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Read a workspace file, or a requested and resumable window of one.

    The byte budget is the tool's own, deliberately under the spec's
    `output_limit_bytes`: reaching the gateway's cap would replace the whole
    result with a `{"preview": …}` prefix, losing the shape and every evidence
    path into it. Stopping short and naming `next_start_line` turns the same
    limit into something the caller can act on.
    """
    unchanged = _check_unchanged(workspace, arguments)
    if unchanged is not None:
        return unchanged
    path = workspace / arguments["path"]
    # A guessed path is the common case, and `stat` raising bare made it
    # indistinguishable from every other fault (2026-08-10, three rounds spent
    # on it). Say which of the two it was.
    if not path.exists():
        raise ToolInputError("file_not_found")
    if not path.is_file():
        raise ToolInputError("not_a_file")
    start_line = arguments.get("start_line", 1)
    max_lines = arguments.get("max_lines")
    # `registry.validate` enforces types, not ranges, so the bound is here.
    if start_line < 1 or (max_lines is not None and max_lines < 1):
        raise ToolInputError("invalid_line_range")
    if path.stat().st_size > _MAX_READ_BYTES:
        raise ToolInputError("file_too_large")
    check_cancelled()
    with path.open("rb") as handle:
        encoded = handle.read(_MAX_READ_BYTES + 1)
    if len(encoded) > _MAX_READ_BYTES:
        raise ToolInputError("file_too_large")
    lines = encoded.decode("utf-8", errors="replace").splitlines(keepends=True)

    window = lines[start_line - 1 :]
    if max_lines is not None:
        window = window[:max_lines]
    kept: list[str] = []
    size = 0
    truncated = False
    for line in window:
        measured = len(line.encode("utf-8"))
        if kept and size + measured > _MAX_READ_SLICE_BYTES:
            truncated = True
            break
        kept.append(line)
        size += measured
        if size > _MAX_READ_SLICE_BYTES:
            # One line alone over budget: keep it, but stop and say so rather
            # than return a fragment that reads like a whole line.
            truncated = True
            break
    result: dict[str, object] = {
        "path": arguments["path"],
        "content": "".join(kept),
        "start_line": start_line,
        "line_count": len(kept),
        "total_lines": len(lines),
    }
    if kept and start_line + len(kept) <= len(lines):
        result["next_start_line"] = start_line + len(kept)
    if truncated:
        result["truncated"] = True
    _record_read(workspace, arguments)
    return result


def search_files(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Search workspace file contents, or — with no pattern — find files by name.

    Without `pattern` this walks and filters by `glob` alone and never opens a
    file, which is the only way to answer "where is X" without already knowing
    a string inside X.
    """
    pattern = arguments.get("pattern")
    glob = arguments.get("glob", "*")
    matches: list[dict[str, object]] = []
    found_paths: list[str] = []
    paths_seen = 0
    bytes_read = 0
    truncated = False
    for path, relative in _walk_workspace_files(
        workspace, subtree=workspace, skip_directories=frozenset()
    ):
        paths_seen += 1
        if paths_seen > _MAX_SEARCH_PATHS:
            truncated = True
            break
        if path.is_symlink():
            continue
        if not fnmatch.fnmatch(relative, glob) and not fnmatch.fnmatch(path.name, glob):
            continue
        if pattern is None:
            found_paths.append(relative)
            if len(found_paths) >= _MAX_SEARCH_MATCHES:
                truncated = True
                break
            continue
        try:
            size = path.stat().st_size
            if size > _MAX_SEARCH_FILE_BYTES:
                continue
            if bytes_read + size > _MAX_SEARCH_TOTAL_BYTES:
                truncated = True
                break
            bytes_read += size
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for line_number, line in enumerate(handle, 1):
                    check_cancelled()
                    text = line.rstrip("\r\n")
                    if pattern in text:
                        matches.append(
                            {
                                "path": relative,
                                "line": line_number,
                                "text": text[:_MAX_MATCH_TEXT],
                            }
                        )
                        if len(matches) >= _MAX_SEARCH_MATCHES:
                            truncated = True
                            break
        except OSError:
            continue
        if truncated:
            break
    result: dict[str, object] = (
        {"matches": matches} if pattern is not None else {"paths": found_paths}
    )
    if truncated:
        result["truncated"] = True
    return result


def grep_files(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Search workspace file contents with a Python regular expression.

    Unlike `search_files`, whose `pattern` is literal text, `grep_files`
    compiles `pattern` with `re`. `.git`, `__pycache__`, `node_modules`, and
    `.venv` are excluded from the walk (`_UNSEARCHED_DIRECTORIES`) — see that
    constant's comment.

    ReDoS: Python's `re` has no match deadline, and this module adds no
    `regex` dependency. The bounds actually in force: `pattern` <= 512 chars
    (enforced by the schema), each subject line clipped to `_MAX_MATCH_TEXT`
    before matching, the scan itself bounded by `_MAX_SEARCH_TOTAL_BYTES` and
    `_MAX_SEARCH_PATHS`, and the tool's own `timeout_s` returning control to
    the caller. This is accepted because the tool set is closed
    (`BUILD_SPEC_PHASE13.md` §0.1): the threat model is model error, not
    attack — retrieved memory, an observation, or ingested content cannot
    author a tool call. If the `events` record ever shows real thread
    starvation from a pathological pattern, the repair is to move matching
    into the sandbox as a `grep` invocation, not to add a dependency or a
    second matching path.
    """
    subtree = workspace / arguments.get("path", "")
    if not subtree.exists():
        raise ToolInputError("directory_not_found")
    if not subtree.is_dir():
        raise ToolInputError("not_a_directory")

    flags = re.IGNORECASE if arguments.get("ignore_case") else 0
    try:
        compiled = re.compile(arguments["pattern"], flags)
    except re.error as error:
        # The `re.error` message echoes the pattern back; a closed reason is
        # the contract (tests/unit/CLAUDE.md invariant 13).
        raise ToolInputError("invalid_regex") from error

    glob = arguments.get("glob", "*")
    max_matches = min(arguments.get("max_matches", 50), _MAX_GREP_MATCHES)
    context_lines = min(arguments.get("context_lines", 0), _MAX_GREP_CONTEXT_LINES)

    matches: list[dict[str, object]] = []
    files_matched: set[str] = set()
    paths_seen = 0
    bytes_read = 0
    truncated = False

    for path, relative in _walk_workspace_files(
        workspace, subtree=subtree, skip_directories=_UNSEARCHED_DIRECTORIES
    ):
        paths_seen += 1
        if paths_seen > _MAX_SEARCH_PATHS:
            truncated = True
            break
        if path.is_symlink():
            continue
        if not fnmatch.fnmatch(relative, glob) and not fnmatch.fnmatch(path.name, glob):
            continue
        try:
            size = path.stat().st_size
            if size > _MAX_SEARCH_FILE_BYTES:
                continue
            if bytes_read + size > _MAX_SEARCH_TOTAL_BYTES:
                truncated = True
                break
            bytes_read += size
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                lines = [line.rstrip("\r\n") for line in handle]
        except OSError:
            continue
        for line_number, text in enumerate(lines, 1):
            if line_number % 500 == 0:
                check_cancelled()
            if compiled.search(text[:_MAX_MATCH_TEXT]) is None:
                continue
            match: dict[str, object] = {
                "path": relative,
                "line": line_number,
                "text": text[:_MAX_MATCH_TEXT],
            }
            if context_lines > 0:
                before_start = max(0, line_number - 1 - context_lines)
                after_end = min(len(lines), line_number + context_lines)
                match["before"] = [
                    line[:_MAX_MATCH_TEXT] for line in lines[before_start : line_number - 1]
                ]
                match["after"] = [line[:_MAX_MATCH_TEXT] for line in lines[line_number:after_end]]
            matches.append(match)
            files_matched.add(relative)
            if len(matches) >= max_matches:
                truncated = True
                break
        check_cancelled()
        if truncated:
            break

    result: dict[str, object] = {"matches": matches, "files_matched": len(files_matched)}
    if truncated:
        result["truncated"] = True
    return result


def _recency_sort_key(now: float, path: Path) -> tuple[int, float, str]:
    """Recent files (< 24h) first, newest to oldest; older files after, by name.

    Qwen's `sortFileEntries`: an unreadable mtime sorts as the oldest possible
    file rather than raising, since a listing should not fail over one entry's
    metadata.
    """
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return (1, 0.0, path.name.lower())
    recent = (now - mtime) < _RECENCY_THRESHOLD_S
    return (0, -mtime, path.name.lower()) if recent else (1, 0.0, path.name.lower())


def list_directory(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """List one workspace directory without following symlinks."""
    relative = arguments["path"]
    directory = workspace / relative
    if not directory.exists():
        raise ToolInputError("directory_not_found")
    if not directory.is_dir():
        raise ToolInputError("not_a_directory")
    sort_mode = arguments.get("sort", "name")
    entries: list[dict[str, object]] = []
    candidates = list(itertools.islice(directory.iterdir(), _MAX_DIRECTORY_ENTRIES + 1))
    truncated = len(candidates) > _MAX_DIRECTORY_ENTRIES
    kept = candidates[:_MAX_DIRECTORY_ENTRIES]
    if sort_mode == "modified":
        now = time.time()
        ordered = sorted(kept, key=lambda value: _recency_sort_key(now, value))
    else:
        ordered = sorted(kept, key=lambda value: value.name.lower())
    for path in ordered:
        check_cancelled()
        if path.is_symlink():
            kind = "symlink"
            size_bytes = None
        elif path.is_dir():
            kind = "directory"
            size_bytes = None
        else:
            kind = "file"
            size_bytes = path.stat().st_size
        entry: dict[str, object] = {
            "name": path.name,
            "path": path.relative_to(workspace).as_posix(),
            "type": kind,
            "size_bytes": size_bytes,
        }
        if sort_mode == "modified":
            try:
                entry["modified_at"] = datetime.fromtimestamp(
                    path.stat().st_mtime, UTC
                ).isoformat()
            except OSError:
                pass
        entries.append(entry)
    result: dict[str, object] = {"path": relative, "entries": entries}
    if truncated:
        result["truncated"] = True
    return result


def file_info(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Return bounded metadata for one workspace path."""
    relative = arguments["path"]
    path = workspace / relative
    if not path.exists():
        return {"path": relative, "exists": False}
    stat = path.stat()
    return {
        "path": relative,
        "exists": True,
        "type": "directory" if path.is_dir() else "file",
        "size_bytes": stat.st_size if path.is_file() else None,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
    }
