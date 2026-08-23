"""Clock and arithmetic builtins. `_evaluate_expression` walks a parsed AST
and admits only the operators in `_BINARY_OPERATORS` and `_UNARY_OPERATORS` —
there is no `eval` here and there must never be one."""

from __future__ import annotations

import ast
import math
import operator
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from harness.temporal import clock_snapshot
from harness.tools.registry import ToolInputError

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


def _aware_timestamp(value: str) -> datetime:
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ToolInputError("invalid_timestamp") from error
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ToolInputError("timezone_required")
    return timestamp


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
