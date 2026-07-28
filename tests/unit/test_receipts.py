"""The durable receipt envelope (invariant 10).

Every tool outcome is stored in one shape, whatever the tool did. Recovery,
evidence resolution, and the answer-claim path all read that shape, so its
stability matters more than its contents — a production failure came from
evidence resolution reading a receipt shape only some tools produced.

The fourth test here is the one that took this file over its budget of three:
`reconciliation` became a sibling of `output` on 2026-07-28, and stored
receipts keep the shape they were written with forever, so "one shape" now
means one *reader* across two generations. Nothing else in the suite states
that, and a reader that quietly stopped seeing old receipts would lose
durable calendar artifacts rather than fail.
"""

from __future__ import annotations

import pytest

from harness.serialization import canonical_json
from harness.tools.receipts import receipt_envelope, reconciliation_evidence, tool_output

ENVELOPE_KEYS = {"error", "ok", "output", "reconciliation", "tool_id", "truncated"}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"tool_id": "web_search", "ok": True, "output": {"results": []}},
        {"tool_id": "web_fetch", "ok": False, "error": "upstream timeout"},
        {"tool_id": "calculate", "ok": True},
    ],
)
def test_the_envelope_always_carries_its_six_keys(kwargs):
    """No consumer should ever need ``receipt.get("truncated", False)``."""
    assert set(receipt_envelope(**kwargs)) == ENVELOPE_KEYS


def test_the_tool_payload_and_the_verifier_evidence_are_reachable_in_both_generations():
    """Receipts written before 2026-07-28 nested evidence inside ``output``.

    They are still in the database and still project into memory, so one
    reader must reach the same two values in either shape — and must not treat
    a tool that genuinely returns a ``result`` field as if it were a wrapper.
    """
    current = receipt_envelope(
        tool_id="mcp.gcal.create_event",
        ok=True,
        output={"mcp_result": "created"},
        reconciliation={"mcp_result": "observed"},
    )
    legacy_completed = {
        "error": None,
        "ok": True,
        "output": {
            "result": {"mcp_result": "created"},
            "reconciliation": {"mcp_result": "observed"},
        },
        "tool_id": "mcp.gcal.create_event",
        "truncated": False,
    }
    legacy_not_observed = {
        "error": "effect_not_observed",
        "ok": False,
        "output": {"reconciliation": {"mcp_result": "observed"}},
        "tool_id": "mcp.gcal.create_event",
        "truncated": False,
    }
    calculator = receipt_envelope(tool_id="calculate", ok=True, output={"expr": "1+1", "result": 2})

    for receipt in (current, legacy_completed):
        assert tool_output(receipt) == {"mcp_result": "created"}
        assert reconciliation_evidence(receipt) == {"mcp_result": "observed"}
    # The legacy did-not-happen shape carried evidence and no payload at all.
    assert tool_output(legacy_not_observed) is None
    assert reconciliation_evidence(legacy_not_observed) == {"mcp_result": "observed"}
    assert tool_output(calculator) == {"expr": "1+1", "result": 2}
    assert reconciliation_evidence(calculator) is None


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
