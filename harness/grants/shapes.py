"""Argument shapes: exact, total, and closed (BUILD_SPEC_PHASE9 §6.1).

A shape binds *every* parameter of a tool call. Each binding is an exact
value, a closed enum, or a bounded numeric range. There are no wildcards, no
regular expressions, and no omitted parameters: a parameter present in a
dispatch but absent from the shape is a non-match, never an ignored extra.

Matching is total and type-strict. Any non-match takes the confirmation path,
which in M35 is every path — nothing consults these shapes for dispatch yet.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

KINDS = ("exact", "enum", "range")

Shape = dict[str, dict[str, Any]]


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _is_number(value: Any) -> bool:
    # `bool` is an `int` subclass; a boolean is never a range value.
    return isinstance(value, int | float) and not isinstance(value, bool)


def validate(shape: Shape) -> None:
    """Raise ``ValueError`` unless every binding is exact, closed, or bounded."""
    if not isinstance(shape, dict) or not shape:
        raise ValueError("shape must bind at least one parameter")
    for name, constraint in shape.items():
        if not isinstance(name, str) or not name:
            raise ValueError("shape parameter names must be non-empty strings")
        if not isinstance(constraint, dict):
            raise ValueError(f"shape binding for {name!r} must be a constraint object")
        kind = constraint.get("kind")
        if kind not in KINDS:
            raise ValueError(f"shape binding for {name!r} has unknown kind {kind!r}")
        if kind == "exact":
            if "value" not in constraint:
                raise ValueError(f"shape binding for {name!r} is missing its exact value")
        elif kind == "enum":
            values = constraint.get("values")
            if not isinstance(values, list) or not values:
                raise ValueError(f"shape binding for {name!r} must enumerate at least one value")
        else:
            low, high = constraint.get("min"), constraint.get("max")
            if not _is_number(low) or not _is_number(high):
                raise ValueError(f"shape binding for {name!r} must be a bounded numeric range")
            if low > high:
                raise ValueError(f"shape binding for {name!r} has an inverted range")


def exact_shape(arguments: dict[str, Any]) -> Shape:
    """Return the all-exact shape of one dispatch's arguments.

    This is the shape a historical execution belongs to, and so the grouping
    key the ledger counts by (§6.2).
    """
    return {name: {"kind": "exact", "value": value} for name, value in arguments.items()}


def digest(shape: Shape) -> str:
    """Return the shape's stable SHA-256, independent of key order."""
    return hashlib.sha256(_canonical(shape).encode("utf-8")).hexdigest()


def _matches_constraint(constraint: dict[str, Any], value: Any) -> bool:
    kind = constraint["kind"]
    if kind == "exact":
        expected = constraint["value"]
        if type(expected) is not type(value):
            return False
        return bool(expected == value)
    if kind == "enum":
        return any(
            type(candidate) is type(value) and candidate == value
            for candidate in constraint["values"]
        )
    if not _is_number(value):
        return False
    return bool(constraint["min"] <= value <= constraint["max"])


def matches(shape: Shape, arguments: dict[str, Any]) -> bool:
    """Return whether a dispatch matches a shape exactly and totally."""
    validate(shape)
    if set(shape) != set(arguments):
        return False
    return all(_matches_constraint(shape[name], value) for name, value in arguments.items())
