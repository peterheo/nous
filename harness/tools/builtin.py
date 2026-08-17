"""Workspace-rooted, read-only builtin tool implementations."""

from __future__ import annotations

import ast
import fnmatch
import itertools
import math
import operator
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from harness.temporal import clock_snapshot
from harness.tools.registry import ToolInputError, ToolRegistry, ToolSpec, check_cancelled

_BINARY_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPERATORS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_MAX_CALCULATION_ABS = 1e100
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_TIME_OF_DAY = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?$")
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


def _aware_timestamp(value: str) -> datetime:
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ToolInputError("invalid_timestamp") from error
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ToolInputError("timezone_required")
    return timestamp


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


def get_current_time(_workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Return either host-local time or UTC without network access."""
    zone = arguments.get("zone", "local")
    return {**clock_snapshot(zone=zone), "zone": zone}


def add_duration(_workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Add a bounded duration to a timezone-aware ISO 8601 timestamp."""
    value = arguments["timestamp"]
    timestamp = _aware_timestamp(value)
    amount = arguments["amount"]
    unit = arguments["unit"]
    duration = timedelta(**{unit: amount})
    if abs(duration) > timedelta(days=365):
        raise ToolInputError("duration_out_of_range")
    try:
        result = timestamp + duration
    except OverflowError as error:
        raise ToolInputError("timestamp_out_of_range") from error
    return {
        "timestamp": value,
        "amount": amount,
        "unit": unit,
        "iso8601": result.isoformat(),
        "weekday": _WEEKDAYS[result.weekday()],
    }


def next_occurrence(_workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Resolve the next wall-clock instant after an aware timestamp.

    For IANA zones, nonexistent spring-forward times are shifted forward by
    the DST gap and ambiguous fall-back times select the earlier (fold=0)
    occurrence.
    """
    value = arguments["timestamp"]
    timestamp = _aware_timestamp(value)
    timezone_name = arguments.get("timezone")
    if timezone_name is not None:
        try:
            timestamp = timestamp.astimezone(ZoneInfo(timezone_name))
        except ZoneInfoNotFoundError as error:
            raise ToolInputError("invalid_timezone") from error
    match = _TIME_OF_DAY.match(arguments["time"])
    if match is None:
        raise ToolInputError("invalid_time")
    weekday = arguments.get("weekday")
    if weekday is not None and weekday not in _WEEKDAYS:
        raise ToolInputError("invalid_weekday")
    hour = int(match.group(1))
    minute = int(match.group(2))
    second = int(match.group(3) or 0)

    def on_date(day) -> datetime:
        wall = datetime(day.year, day.month, day.day, hour, minute, second)
        candidate = wall.replace(tzinfo=timestamp.tzinfo, fold=0)
        if isinstance(timestamp.tzinfo, ZoneInfo):
            # A UTC round trip is the authoritative validity check. For a
            # nonexistent time it normalizes forward by the transition gap.
            candidate = candidate.astimezone(UTC).astimezone(timestamp.tzinfo)
        return candidate

    day = timestamp.date()
    if weekday is None:
        candidate = on_date(day)
        if candidate <= timestamp:
            candidate = on_date(day + timedelta(days=1))
    else:
        day += timedelta(days=(_WEEKDAYS.index(weekday) - timestamp.weekday()) % 7)
        candidate = on_date(day)
        if candidate <= timestamp:
            candidate = on_date(day + timedelta(days=7))
    return {
        "timestamp": value,
        "time": arguments["time"],
        "timezone": timezone_name or str(candidate.tzinfo),
        "weekday": _WEEKDAYS[candidate.weekday()],
        "iso8601": candidate.isoformat(),
    }


def _evaluate_expression(node: ast.AST) -> int | float:
    if isinstance(node, ast.Expression):
        return _evaluate_expression(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in {int, float}:
        value = node.value
    elif isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPERATORS:
        value = _UNARY_OPERATORS[type(node.op)](_evaluate_expression(node.operand))
    elif isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPERATORS:
        left = _evaluate_expression(node.left)
        right = _evaluate_expression(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 12:
            raise ToolInputError("exponent_too_large")
        value = _BINARY_OPERATORS[type(node.op)](left, right)
    else:
        raise ToolInputError("unsupported_expression")
    if (
        isinstance(value, complex)
        or (isinstance(value, float) and not math.isfinite(value))
        or abs(value) > _MAX_CALCULATION_ABS
    ):
        raise ToolInputError("result_out_of_range")
    return value


def calculate(_workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Evaluate bounded arithmetic without names, calls, or code execution."""
    expression = arguments["expression"]
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as error:
        # `SyntaxError` carries the offending text in its message, so it is
        # named rather than surfaced.
        raise ToolInputError("invalid_expression") from error
    if sum(1 for _ in ast.walk(tree)) > 64:
        raise ToolInputError("expression_too_complex")
    return {"expression": expression, "result": _evaluate_expression(tree)}


def build_registry(
    *,
    write_file_max_bytes: int | None = None,
    allowed_hosts: tuple[str, ...] = (),
    code_enabled: bool = False,
    command_timeout_s: int = 300,
    command_output_limit_bytes: int = 200_000,
) -> ToolRegistry:
    registry = ToolRegistry(allowed_hosts=set(allowed_hosts))
    registry.register(
        ToolSpec(
            tool_id="add_duration",
            description=(
                "Add a relative duration to a timezone-aware RFC3339/ISO 8601 timestamp, such as "
                "3 minutes to the iso8601 value in the CURRENT INSTANT block, or to the output of "
                "get_current_time where that tool is offered. Use this instead of calculate for "
                "duration arithmetic; to reach a specific wall-clock time or weekday, use "
                "next_occurrence instead. The result is returned at receipt path output.iso8601 "
                "and its weekday name at output.weekday."
            ),
            input_schema={
                "type": "object",
                "required": ["timestamp", "amount", "unit"],
                "additionalProperties": False,
                "properties": {
                    "timestamp": {
                        "type": "string",
                        "maxLength": 128,
                        "description": "Timezone-aware RFC3339/ISO 8601 timestamp.",
                    },
                    "amount": {
                        "type": "integer",
                        "description": "Signed whole-number duration, bounded to 365 days.",
                    },
                    "unit": {
                        "type": "string",
                        "enum": ["seconds", "minutes", "hours", "days"],
                    },
                },
            },
            handler=add_duration,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="calculate",
            description=(
                "Evaluate numeric-only arithmetic using numbers, parentheses, +, -, *, /, //, %, "
                "and **. Never use this for dates, times, timestamps, or durations; use "
                "add_duration instead. The numeric answer is returned at receipt path "
                "output.result."
            ),
            input_schema={
                "type": "object",
                "required": ["expression"],
                "additionalProperties": False,
                "properties": {"expression": {"type": "string", "maxLength": 256}},
            },
            handler=calculate,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="file_info",
            description="Inspect the type, size, and modification time of a workspace path.",
            input_schema={
                "type": "object",
                "required": ["path"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 4096, "format": "workspace_path"}
                },
            },
            handler=file_info,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="get_current_time",
            description=(
                "Get the current host-local time or UTC time; the timezone-aware timestamp is "
                "returned at receipt path output.iso8601, its IANA timezone at output.timezone, "
                "its date at output.date, and its weekday name at output.weekday."
            ),
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {"zone": {"type": "string", "enum": ["local", "UTC"]}},
            },
            handler=get_current_time,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="list_directory",
            description="List immediate files and subdirectories inside a workspace directory.",
            input_schema={
                "type": "object",
                "required": ["path"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 4096, "format": "workspace_path"}
                },
            },
            handler=list_directory,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="next_occurrence",
            description=(
                "Resolve the first instant strictly after a timezone-aware timestamp that lands "
                "on a 24-hour wall-clock time, optionally on a named weekday. Use this for "
                "requests like 'next Friday at 2pm' or 'tomorrow at 09:00' instead of chaining "
                "add_duration offsets. The resolved timestamp is returned at receipt path "
                "output.iso8601 and its weekday name at output.weekday."
            ),
            input_schema={
                "type": "object",
                "required": ["timestamp", "time"],
                "additionalProperties": False,
                "properties": {
                    "timestamp": {
                        "type": "string",
                        "maxLength": 128,
                        "description": (
                            "Timezone-aware RFC3339/ISO 8601 timestamp to search after: the "
                            "iso8601 value in the CURRENT INSTANT block, or the output of "
                            "get_current_time where that tool is offered."
                        ),
                    },
                    "time": {
                        "type": "string",
                        "maxLength": 8,
                        "description": "Target 24-hour wall-clock time, HH:MM or HH:MM:SS.",
                    },
                    "weekday": {"type": "string", "enum": list(_WEEKDAYS)},
                    "timezone": {
                        "type": "string",
                        "maxLength": 128,
                        "description": (
                            "IANA timezone, normally the timezone named in the CURRENT TIME block "
                            "or output.timezone from get_current_time. Pass it so dates crossing "
                            "daylight-saving transitions retain wall time."
                        ),
                    },
                },
            },
            handler=next_occurrence,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="read_file",
            description=(
                "Read a UTF-8 text file inside the configured workspace. Returns the text at "
                "receipt path output.content, the file's length at output.total_lines, and the "
                "window actually read at output.start_line and output.line_count. Pass start_line "
                "and max_lines to read one window of a large file; when more remains, "
                "output.next_start_line gives the start_line to pass next. Use search_files to "
                "find a path first — a guessed path fails with invalid_input:file_not_found."
            ),
            input_schema={
                "type": "object",
                "required": ["path"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 4096, "format": "workspace_path"},
                    "start_line": {
                        "type": "integer",
                        "description": "First line to read, 1-based. Defaults to the file start.",
                    },
                    "max_lines": {
                        "type": "integer",
                        "description": "How many lines to return. Defaults to the whole file.",
                    },
                },
            },
            handler=read_file,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="search_files",
            description=(
                "Find files in the configured workspace, by name or by content. With glob alone, "
                "returns the matching paths at receipt path output.paths — this is how to locate "
                "a file whose contents you do not know. With pattern, returns the matching lines "
                "at output.matches, each carrying path, line, and text; pattern is matched as "
                "plain case-sensitive text, not a regular expression. output.truncated marks a "
                "result cut short by the walk limits."
            ),
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "pattern": {
                        "type": "string",
                        "maxLength": 4096,
                        "description": "Literal text to find in file contents. Omit to search by "
                        "name alone.",
                    },
                    "glob": {
                        "type": "string",
                        "maxLength": 4096,
                        "format": "workspace_glob",
                        "description": "Filename or path pattern, such as *.toml or src/*.py.",
                    },
                },
            },
            handler=search_files,
            parallel_safe=True,
        )
    )
    if write_file_max_bytes is not None:
        from harness.tools.write import register_write_file

        register_write_file(registry, max_bytes=write_file_max_bytes)
        # Phase 13 §4: with `[code].enabled = false` the tool is not registered
        # at all, so a task cannot reach it however its plan is written. The
        # switch gates the capability, not merely the offer.
        if code_enabled:
            from harness.tools.code import register_edit_file
            from harness.tools.sandbox import register_run_command

            register_edit_file(registry, max_bytes=write_file_max_bytes)
            # Registers only if a sandbox can actually be created here (§6.4.3).
            # A missing or refused `bwrap` leaves the tool absent rather than
            # degraded: there is no second execution path to fall back to.
            register_run_command(
                registry,
                timeout_s=command_timeout_s,
                output_limit_bytes=command_output_limit_bytes,
            )
    return registry
