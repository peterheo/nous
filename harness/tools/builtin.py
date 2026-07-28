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
from harness.tools.registry import ToolRegistry, ToolSpec, check_cancelled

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
        raise ValueError("invalid_timestamp") from error
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("timezone_required")
    return timestamp


def read_file(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    path = workspace / arguments["path"]
    if path.stat().st_size > _MAX_READ_BYTES:
        raise ValueError("file_too_large")
    check_cancelled()
    with path.open("rb") as handle:
        encoded = handle.read(_MAX_READ_BYTES + 1)
    if len(encoded) > _MAX_READ_BYTES:
        raise ValueError("file_too_large")
    content = encoded.decode("utf-8", errors="replace")
    return {"path": arguments["path"], "content": content}


def search_files(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    pattern = arguments["pattern"]
    glob = arguments.get("glob", "*")
    matches: list[dict[str, object]] = []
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
    result: dict[str, object] = {"matches": matches}
    if truncated:
        result["truncated"] = True
    return result


def list_directory(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """List one workspace directory without following symlinks."""
    relative = arguments["path"]
    directory = workspace / relative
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
        raise ValueError("duration_out_of_range")
    try:
        result = timestamp + duration
    except OverflowError as error:
        raise ValueError("timestamp_out_of_range") from error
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
            raise ValueError("invalid_timezone") from error
    match = _TIME_OF_DAY.match(arguments["time"])
    if match is None:
        raise ValueError("invalid_time")
    weekday = arguments.get("weekday")
    if weekday is not None and weekday not in _WEEKDAYS:
        raise ValueError("invalid_weekday")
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
            raise ValueError("exponent_too_large")
        value = _BINARY_OPERATORS[type(node.op)](left, right)
    else:
        raise ValueError("unsupported_expression")
    if (
        isinstance(value, complex)
        or (isinstance(value, float) and not math.isfinite(value))
        or abs(value) > _MAX_CALCULATION_ABS
    ):
        raise ValueError("result_out_of_range")
    return value


def calculate(_workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Evaluate bounded arithmetic without names, calls, or code execution."""
    expression = arguments["expression"]
    tree = ast.parse(expression, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 64:
        raise ValueError("expression_too_complex")
    return {"expression": expression, "result": _evaluate_expression(tree)}


def build_registry(
    *,
    write_file_max_bytes: int | None = None,
    allowed_hosts: tuple[str, ...] = (),
) -> ToolRegistry:
    registry = ToolRegistry(allowed_hosts=set(allowed_hosts))
    registry.register(
        ToolSpec(
            tool_id="add_duration",
            description=(
                "Add a relative duration to a timezone-aware RFC3339/ISO 8601 timestamp, such as "
                "3 minutes to the output of get_current_time. Use this instead of calculate for "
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
                            "Timezone-aware RFC3339/ISO 8601 timestamp to search after, usually "
                            "the output of get_current_time."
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
                            "IANA timezone, normally output.timezone from get_current_time. Pass "
                            "it so dates crossing daylight-saving transitions retain wall time."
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
            description="Read a UTF-8 text file inside the configured workspace.",
            input_schema={
                "type": "object",
                "required": ["path"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 4096, "format": "workspace_path"}
                },
            },
            handler=read_file,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="search_files",
            description="Search text files inside the configured workspace.",
            input_schema={
                "type": "object",
                "required": ["pattern"],
                "additionalProperties": False,
                "properties": {
                    "pattern": {"type": "string", "maxLength": 4096},
                    "glob": {"type": "string", "maxLength": 4096, "format": "workspace_glob"},
                },
            },
            handler=search_files,
            parallel_safe=True,
        )
    )
    if write_file_max_bytes is not None:
        from harness.tools.write import register_write_file

        register_write_file(registry, max_bytes=write_file_max_bytes)
    return registry
