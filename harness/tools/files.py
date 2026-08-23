"""The four read-only workspace tools. Registration and their schemas live in
`builtin.py`; these are the callables it registers."""

from __future__ import annotations

import fnmatch
import itertools
import os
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


def read_file(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Read a workspace file, or a requested and resumable window of one.

    The byte budget is the tool's own, deliberately under the spec's
    `output_limit_bytes`: reaching the gateway's cap would replace the whole
    result with a `{"preview": …}` prefix, losing the shape and every evidence
    path into it. Stopping short and naming `next_start_line` turns the same
    limit into something the caller can act on.
    """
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
    for root, directories, filenames in os.walk(workspace, followlinks=False):
        check_cancelled()
        directories[:] = sorted(
            name for name in directories if not (Path(root) / name).is_symlink()
        )
        filenames.sort()
        for name in filenames:
            check_cancelled()
            paths_seen += 1
            if paths_seen > _MAX_SEARCH_PATHS:
                truncated = True
                break
            path = Path(root) / name
            if path.is_symlink():
                continue
            relative = path.relative_to(workspace).as_posix()
            if not fnmatch.fnmatch(relative, glob) and not fnmatch.fnmatch(name, glob):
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
        if truncated:
            break
    result: dict[str, object] = (
        {"matches": matches} if pattern is not None else {"paths": found_paths}
    )
    if truncated:
        result["truncated"] = True
    return result


def list_directory(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """List one workspace directory without following symlinks."""
    relative = arguments["path"]
    directory = workspace / relative
    if not directory.exists():
        raise ToolInputError("directory_not_found")
    if not directory.is_dir():
        raise ToolInputError("not_a_directory")
    entries: list[dict[str, object]] = []
    candidates = list(itertools.islice(directory.iterdir(), _MAX_DIRECTORY_ENTRIES + 1))
    truncated = len(candidates) > _MAX_DIRECTORY_ENTRIES
    for path in sorted(candidates[:_MAX_DIRECTORY_ENTRIES], key=lambda value: value.name.lower()):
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
        entries.append(
            {
                "name": path.name,
                "path": path.relative_to(workspace).as_posix(),
                "type": kind,
                "size_bytes": size_bytes,
            }
        )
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
