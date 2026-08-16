"""Gmail listing metadata survives secret redaction on the real gateway path.

The bridge deliberately returns only fixed message metadata.  If one field in
that projection resembles a credential, the gateway must redact that field in
place: silently dropping the whole row turns a real Primary message into a
false "no mail" answer.  Unknown MCP result shapes still use the generic
whole-result fail-closed policy; this test covers only the acknowledged Gmail
listing projection.
"""

from __future__ import annotations

import json

from harness.config import AgentSettings
from harness.mcp.client import MCPCallResult, McpRequest
from harness.store import events, mcp, tasks
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolSpec

TRACE = "trace_gmail_observation"
SECRET = "xQ7#vZ2!pL9@wR4$kT6%nJ8^mB3&cF5*"
WRAPPER_ONLY = "q7V!2z@9L#4p$8R%3m^6N"
MESSAGE = {
    "from": "Reservations <bookings@restaurant.example>",
    "label_ids": ["INBOX", "CATEGORY_PERSONAL"],
    "message_id": "18f8123456789abc",
    "received_at": "2026-08-10T17:30:00Z",
    "subject": f"Your table is confirmed — token: {SECRET}",
    "thread_id": "18f8123456789abc",
}
LABEL_MESSAGE = {
    **MESSAGE,
    "label_ids": ["INBOX", SECRET],
    "message_id": "18f8000000000001",
    "subject": "A safely projected message",
    "thread_id": "18f8000000000001",
}
WRAPPER_MESSAGE = {
    **MESSAGE,
    "message_id": "18f8000000000002",
    "subject": WRAPPER_ONLY,
    "thread_id": "18f8000000000002",
}
UNKNOWN_MESSAGE = {
    **MESSAGE,
    "message_id": "18f8fedcba987654",
    "subject": "A second message",
    "thread_id": "18f8fedcba987654",
    "snippet": f"Unacknowledged projection field — token: {SECRET}",
}


class _GmailManager:
    async def call_tool(self, server, tool, arguments, *, credential=None):
        assert (server, tool, credential) == ("gmail", "list_messages", None)
        assert arguments == {"query": "newer_than:14d"}
        return MCPCallResult(
            content="",
            structured_content={
                "results": [MESSAGE, LABEL_MESSAGE, WRAPPER_MESSAGE, UNKNOWN_MESSAGE],
                "truncated": False,
            },
            is_error=False,
        )


async def test_one_unsafe_subject_redacts_in_place_without_hiding_the_primary_message(
    database, tmp_path
):
    server = mcp.add_server(
        database,
        name="gmail",
        transport="stdio",
        purpose="test Gmail listing",
        command="/bin/false",
        args=[],
        trace_id=TRACE,
    )
    mcp.set_enabled(database, server.server_id, True, trace_id=TRACE)
    registry = build_registry()
    spec = ToolSpec(
        tool_id="mcp.gmail.list_messages",
        description="List Gmail messages",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
        handler=lambda _workspace, arguments: McpRequest(
            "gmail",
            "list_messages",
            {key: value for key, value in arguments.items() if not key.startswith("_")},
        ),
        side_effect_level="external",
        confirmation_policy="always",
        provider="MCP server gmail",
        hosts=("local-process",),
        data_categories=("Gmail query",),
        mcp_server_id=server.server_id,
        mcp_tool_name="list_messages",
    )
    registry.register_dynamic("gmail", spec)
    gateway = ToolGateway(
        database,
        registry,
        tmp_path,
        mcp_manager=_GmailManager(),
    )

    task = tasks.create(
        database,
        goal="Find recent reservation emails",
        budgets=AgentSettings().budget_snapshot(),
        trace_id=TRACE,
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "List recent Gmail messages",
                "tools": [spec.tool_id],
                "completion_criteria": [
                    {
                        "text": "The listing was retrieved",
                        "verification": "observational",
                        "evidence": "latest.output.mcp_result.results",
                    }
                ],
            }
        ],
        trace_id=TRACE,
    )
    step = tasks.active_step(database, task.task_id)
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id=spec.tool_id,
        arguments={"query": "newer_than:14d"},
        idempotency_key="gmail-list-redaction",
        trace_id=TRACE,
        requires_confirmation=True,
        external_disclosure=spec.disclosure(opt_in_source="confirmation"),
    )
    action = tasks.confirm_action(database, task.task_id, action.action_id, trace_id=TRACE)

    result = await gateway.execute(
        spec.tool_id,
        action.arguments,
        allowed_tools={spec.tool_id},
        trace_id=TRACE,
        session_id=None,
        action_id=action.action_id,
        task_id=task.task_id,
        idempotency_key=action.idempotency_key,
    )

    assert result.ok is True
    listed, label_redacted, wrapper_redacted = result.output["mcp_result"]["results"]
    assert listed["message_id"] == MESSAGE["message_id"]
    assert listed["from"] == MESSAGE["from"]
    assert listed["subject"] == "Your table is confirmed — token: [REDACTED]"
    assert listed["redacted_fields"] == ["subject"]
    assert label_redacted["label_ids"] == ["INBOX", "[REDACTED]"]
    assert label_redacted["redacted_fields"] == ["label_ids"]
    assert wrapper_redacted["subject"] == "[REDACTED]"
    assert wrapper_redacted["redacted_fields"] == ["subject"]
    assert result.output["mcp_result"]["redacted_results"] == 1
    assert SECRET not in json.dumps(result.output)
    task_events = [event for event in events.list_events(database) if event.task_id == task.task_id]
    assert any(
        event.type == "tool_tokens_redacted" and event.payload["patterns"] == ["high_entropy"]
        for event in task_events
    )
    assert any(
        event.type == "tool_result_redacted" and event.payload["dropped"] == 1
        for event in task_events
    ), "an unacknowledged result shape must keep the generic fail-closed policy"
