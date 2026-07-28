"""Phase 9's closed argument-shape policy.

This one invariant was accidentally omitted by the 2026-07-28 suite rebuild.
It justifies the directory's small budget overage: a standing grant's shape is
an authorization boundary, not an implementation helper.
"""

from __future__ import annotations

import pytest

from harness.grants import shapes


def test_grant_shapes_are_closed_total_type_strict_and_stable():
    shape = {
        "calendar": {"kind": "enum", "values": ["primary", "work"]},
        "count": {"kind": "range", "min": 1, "max": 10},
        "notify": {"kind": "exact", "value": False},
    }

    shapes.validate(shape)
    assert shapes.matches(shape, {"calendar": "primary", "count": 1, "notify": False})
    assert shapes.matches(shape, {"calendar": "work", "count": 10, "notify": False})

    for non_match in (
        {"calendar": "other", "count": 5, "notify": False},
        {"calendar": "primary", "count": 11, "notify": False},
        {"calendar": "primary", "count": "5", "notify": False},
        {"calendar": "primary", "count": True, "notify": False},
        {"calendar": "primary", "count": 5},
        {"calendar": "primary", "count": 5, "notify": False, "extra": 1},
    ):
        assert not shapes.matches(shape, non_match)

    for open_shape in (
        {},
        {"q": {"kind": "wildcard"}},
        {"q": {"kind": "regex", "pattern": ".*"}},
        {"q": {"kind": "enum", "values": []}},
        {"q": {"kind": "range", "min": 1}},
        {"q": "primary"},
    ):
        with pytest.raises(ValueError, match="shape"):
            shapes.validate(open_shape)

    assert shapes.digest(shapes.exact_shape({"b": 2, "a": 1})) == shapes.digest(
        shapes.exact_shape({"a": 1, "b": 2})
    )
