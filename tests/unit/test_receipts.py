"""The durable receipt envelope (invariant 10).

Every tool outcome is stored in one shape, whatever the tool did. Recovery,
evidence resolution, and the answer-claim path all read that shape, so its
stability matters more than its contents — a production failure came from
evidence resolution reading a receipt shape only some tools produced.
"""

from __future__ import annotations

import pytest

from harness.serialization import canonical_json
from harness.tools.receipts import receipt_envelope

ENVELOPE_KEYS = {"error", "ok", "output", "tool_id", "truncated"}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"tool_id": "web_search", "ok": True, "output": {"results": []}},
        {"tool_id": "web_fetch", "ok": False, "error": "upstream timeout"},
        {"tool_id": "calculate", "ok": True},
    ],
)
def test_the_envelope_always_carries_its_five_keys(kwargs):
    """No consumer should ever need ``receipt.get("truncated", False)``."""
    assert set(receipt_envelope(**kwargs)) == ENVELOPE_KEYS


def test_ok_is_the_only_authority_on_success_and_truncation_is_orthogonal():
    """An empty-looking error is not success, a present output is not
    success, and a truncated observation is real evidence — if truncation
    implied failure, every long page would look like an error."""
    failed_with_output = receipt_envelope(
        tool_id="web_fetch", ok=False, output={"partial": True}, error="cut off"
    )
    truncated_success = receipt_envelope(
        tool_id="web_fetch", ok=True, output="first 200 kB", truncated=True
    )

    assert failed_with_output["ok"] is False
    assert receipt_envelope(tool_id="write_file", ok=True)["ok"] is True
    assert (truncated_success["ok"], truncated_success["truncated"]) == (True, True)


def test_the_envelope_is_stable_under_canonical_serialization():
    """Receipts are hashed and compared, so key order must not depend on the
    order the caller passed its arguments in."""
    first = receipt_envelope(tool_id="web_search", ok=True, output={"b": 1, "a": 2})
    second = receipt_envelope(output={"a": 2, "b": 1}, ok=True, tool_id="web_search")

    assert canonical_json(first) == canonical_json(second)
    assert first == second
