"""The extracted gateway stages keep their fail-closed contracts.

``ToolGateway`` is still the public boundary; these pin the two seams the split
created — the pure observation normalizer and the failure classifier — so a
later change to either cannot quietly widen what reaches the model or blur what
gets audited. End-to-end gate behaviour stays covered by the gateway, egress,
MCP, confirmation, and receipt suites.
"""

from __future__ import annotations

from harness.mcp.client import MCPProtocolError
from harness.tools.credentials import CredentialUnavailable
from harness.tools.egress import EgressDenied
from harness.tools.gateway import _failure_reason
from harness.tools.observation import normalize

SECRET = "aB3$dE5&gH7*jK9@mN1#pQ4%tV6!xZ8"


def _normalize(output, *, limit=100_000, max_redactions=10, external=False):
    return normalize(
        output,
        output_limit_bytes=limit,
        max_redactions=max_redactions,
        external=external,
    )


def test_a_clean_output_passes_through_unchanged():
    result = _normalize({"body": {"city": "Boston"}})

    assert result.ok is True
    assert result.output == {"body": {"city": "Boston"}}
    assert result.truncated is False
    assert result.redaction_count == 0


def test_a_detected_secret_is_redacted_rather_than_returned():
    result = _normalize({"body": f"token {SECRET}"})

    assert SECRET not in str(result.output)
    assert result.redaction_count == 1
    assert result.redaction_patterns == ["high_entropy"]


def test_redaction_happens_before_the_cap_so_truncation_never_hides_a_secret():
    """A cap that ran first would drop the evidence and report a clean result."""
    padding = "x" * 4000
    result = _normalize({"body": f"{padding} {SECRET}"}, limit=512)

    assert SECRET not in str(result.output)
    assert result.truncated is True
    assert result.redaction_count == 1


def test_a_dense_body_fails_closed_instead_of_arriving_mostly_scrubbed():
    result = _normalize({"body": [f"{SECRET}{index}" for index in range(12)]}, max_redactions=10)

    assert result.ok is False
    assert result.failure_reason == "secret_detected"
    assert result.output == {"redacted": True, "secret_pattern": "high_entropy"}


def test_an_already_redacted_output_is_not_rescanned_but_still_fails():
    result = _normalize({"redacted": True, "secret_pattern": "aws_key"})

    assert result.failure_reason == "secret_detected"
    assert result.redaction_count == 0


def test_the_mcp_error_marker_fails_the_call_and_leaves_the_observation():
    result = _normalize({"mcp_result": "no such event", "_mcp_tool_error": True})

    assert result.failure_reason == "mcp_tool_error"
    assert "_mcp_tool_error" not in result.output


def test_a_provider_error_status_only_counts_for_external_tools():
    body = {"status_code": 502, "body": "upstream is down"}

    assert _normalize(dict(body), external=True).failure_reason == "provider_http_error"
    assert _normalize(dict(body), external=False).ok is True


def test_a_redacted_external_failure_keeps_its_status_code():
    """The status is what reconciliation reads; scrubbing must not erase it."""
    result = _normalize(
        {"status_code": 500, "body": [f"{SECRET}{index}" for index in range(12)]},
        max_redactions=10,
        external=True,
    )

    assert result.output["status_code"] == 500
    # The mcp/provider/secret precedence is unchanged: the provider error wins.
    assert result.failure_reason == "provider_http_error"


def test_failures_map_to_their_audited_reasons_in_the_original_order():
    assert _failure_reason(TimeoutError()) == "timeout"
    assert _failure_reason(EgressDenied("host_not_allowed")) == "host_not_allowed"
    assert _failure_reason(CredentialUnavailable("credential_missing")) == "credential_missing"
    assert _failure_reason(MCPProtocolError("mcp_server_removed")) == "mcp_server_removed"
    assert (
        _failure_reason(MCPProtocolError("unsupported_server_request"))
        == "mcp_unsupported_server_request"
    )
    assert _failure_reason(MCPProtocolError("bad frame")) == "mcp_error"
    assert _failure_reason(RuntimeError("anything else")) == "execution_error"
