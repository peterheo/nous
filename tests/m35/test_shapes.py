"""M35 acceptance: argument shapes are exact and total (PHASE9 §6.1).

Shapes land in M35 because the ledger groups executions by them. Grant
creation and the gateway standing path are M36 and do not exist yet.
"""

from __future__ import annotations

import pytest

from harness.grants import shapes


def test_exact_shape_of_arguments_binds_every_parameter():
    shape = shapes.exact_shape({"calendar_id": "primary", "count": 5})
    assert shape == {
        "calendar_id": {"kind": "exact", "value": "primary"},
        "count": {"kind": "exact", "value": 5},
    }
    shapes.validate(shape)


def test_digest_is_stable_across_key_order():
    a = shapes.exact_shape({"b": 2, "a": 1})
    b = shapes.exact_shape({"a": 1, "b": 2})
    assert shapes.digest(a) == shapes.digest(b)


def test_digest_distinguishes_values():
    a = shapes.exact_shape({"query": "weather"})
    b = shapes.exact_shape({"query": "news"})
    assert shapes.digest(a) != shapes.digest(b)


@pytest.mark.parametrize(
    "shape",
    [
        {"q": {"kind": "wildcard"}},
        {"q": {"kind": "regex", "pattern": ".*"}},
        {"q": {"kind": "any"}},
        {"q": {"kind": "exact"}},  # missing value
        {"q": {"kind": "enum", "values": []}},  # open/empty enum
        {"q": {"kind": "range"}},  # unbounded
        {"q": {"kind": "range", "min": 1}},  # half-open
        {"q": "primary"},  # bare value, not a constraint
    ],
)
def test_validate_rejects_open_ended_shapes(shape):
    with pytest.raises(ValueError, match="shape"):
        shapes.validate(shape)


def test_validate_rejects_empty_shape():
    with pytest.raises(ValueError, match="shape"):
        shapes.validate({})


def test_exact_match_requires_every_parameter():
    shape = {
        "calendar_id": {"kind": "exact", "value": "primary"},
        "count": {"kind": "exact", "value": 5},
    }
    assert shapes.matches(shape, {"calendar_id": "primary", "count": 5})
    # A parameter present in the dispatch but absent from the shape is a
    # non-match, never an ignored extra.
    assert not shapes.matches(shape, {"calendar_id": "primary", "count": 5, "extra": 1})
    # A parameter the shape binds but the dispatch omits is a non-match.
    assert not shapes.matches(shape, {"calendar_id": "primary"})
    assert not shapes.matches(shape, {"calendar_id": "secondary", "count": 5})


def test_enum_and_range_constraints_are_closed():
    shape = {
        "calendar": {"kind": "enum", "values": ["primary", "work"]},
        "count": {"kind": "range", "min": 1, "max": 10},
    }
    shapes.validate(shape)
    assert shapes.matches(shape, {"calendar": "primary", "count": 1})
    assert shapes.matches(shape, {"calendar": "work", "count": 10})
    assert not shapes.matches(shape, {"calendar": "other", "count": 5})
    assert not shapes.matches(shape, {"calendar": "primary", "count": 11})
    assert not shapes.matches(shape, {"calendar": "primary", "count": 0})


def test_range_rejects_non_numeric_dispatch_values():
    shape = {"count": {"kind": "range", "min": 1, "max": 10}}
    assert not shapes.matches(shape, {"count": "5"})
    assert not shapes.matches(shape, {"count": True})


def test_matching_is_type_strict():
    shape = {"count": {"kind": "exact", "value": 5}}
    assert not shapes.matches(shape, {"count": "5"})
    assert not shapes.matches(shape, {"count": 5.0000001})
