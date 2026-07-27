"""Regression: observational evidence paths must match the receipt envelope.

task_380154df ("what's the weather for tomorrow?", 2026-07-27) died on this.
The first ``web_search`` succeeded and carried the answer, but the planner wrote
``latest.output.results``. Every HTTP tool routes through
``gateway._execute_http``, which wraps the payload as ``{"status_code", "body"}``,
so the resolvable path is ``latest.output.body.results``. The unresolvable path
refused the step twice, revised the plan, and threw the answer away.

The same class recurred one branch later as ``latest.output.mcp_result.text``,
where MCP content actually nests at ``output.mcp_result.results.0.text``.
``_field`` has always supported digit segments for list indices; nothing said so.
"""

from __future__ import annotations

from harness.agent.plan import _EVIDENCE_PATH, _OBSERVATION_GUIDANCE
from harness.agent.validators import _field

# Verbatim shapes taken from the receipts of the failed task.
HTTP_RECEIPT = {
    "error": None,
    "ok": True,
    "output": {
        "status_code": 200,
        "body": {"results": [{"title": "Falls Church, VA Weather", "snippet": "Hi: 84°"}]},
    },
}
MCP_RECEIPT = {
    "error": None,
    "ok": True,
    "output": {"mcp_result": {"results": [{"text": "14 day weather forecast", "url": "x"}]}},
    "tool_id": "mcp.exa.get_contents",
}
LOCAL_RECEIPT = {"error": None, "ok": True, "output": {"iso8601": "2026-07-27T01:09:47Z"}}


def test_http_payload_resolves_only_under_body():
    assert _field(HTTP_RECEIPT, "output.body.results")[0] is True
    # The path the planner actually wrote.
    assert _field(HTTP_RECEIPT, "output.results")[0] is False


def test_mcp_content_resolves_only_through_the_results_index():
    assert _field(MCP_RECEIPT, "output.mcp_result.results.0.text")[0] is True
    # The path the planner actually wrote.
    assert _field(MCP_RECEIPT, "output.mcp_result.text")[0] is False


def test_local_tool_payload_stays_a_direct_child_of_output():
    assert _field(LOCAL_RECEIPT, "output.iso8601")[0] is True


def test_evidence_path_pattern_admits_every_documented_form():
    for path in (
        "latest.ok",
        "latest.output.iso8601",
        "latest.output.body.results",
        "latest.output.mcp_result.results",
        "latest.output.mcp_result.results.0.text",
    ):
        assert _EVIDENCE_PATH.fullmatch(path) is not None, path


def test_guidance_documents_all_three_envelope_shapes_and_indexing():
    guidance = _OBSERVATION_GUIDANCE
    assert "latest.output.body.results" in guidance
    assert "latest.output.mcp_result.results" in guidance
    assert "latest.output.iso8601" in guidance
    assert "latest.output.mcp_result.results.0.text" in guidance
    # The mistake is worth naming explicitly, not just implying.
    assert "Never write latest.output.results" in guidance
