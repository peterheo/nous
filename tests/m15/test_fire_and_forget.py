from __future__ import annotations

from dataclasses import replace

import httpx
import pytest

from harness.agent import recover
from harness.config import AgentSettings, EgressSettings
from harness.store import db, events, tasks
from harness.tools.builtin import build_registry
from harness.tools.egress import EgressExecutor
from harness.tools.external import ExternalRequest
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry, ToolSpec


def _fixture_spec():
    return ToolSpec(
        tool_id="mock_send",
        description="Test-only fire-and-forget send",
        input_schema={
            "type": "object",
            "required": ["recipient", "body"],
            "additionalProperties": False,
            "properties": {
                "recipient": {"type": "string"},
                "body": {"type": "string"},
            },
        },
        handler=lambda _workspace, _arguments: None,
        receipt_class="fire_and_forget",
        side_effect_level="external",
        confirmation_policy="always",
        provider="Mock Send Provider",
        hosts=("send.example.com",),
        data_categories=("recipient", "message body"),
        max_retries=9,
    )


def _pending_send(database):
    registry = ToolRegistry(allowed_hosts={"send.example.com"})
    registry.register(_fixture_spec())
    spec = registry.get("mock_send")
    task = tasks.create(
        database,
        goal="Send the test message",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_test",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_test")
    tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "Send",
                "tools": ["mock_send"],
                "completion_criteria": [
                    {
                        "text": "Attempt recorded",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            }
        ],
        trace_id="trace_test",
    )
    step = tasks.active_step(database, task.task_id)
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="mock_send",
        arguments={"recipient": "person@example.com", "body": "Hello"},
        idempotency_key="send-key",
        trace_id="trace_test",
        requires_confirmation=True,
        external_disclosure=spec.disclosure(host="send.example.com", opt_in_source="confirmation"),
    )
    return registry, task, action


def test_fire_and_forget_is_structurally_always_confirm_and_zero_retry():
    registry = ToolRegistry(allowed_hosts={"send.example.com"})
    registry.register(_fixture_spec())
    assert registry.get("mock_send").max_retries == 0
    with pytest.raises(ValueError):
        registry.register(
            replace(_fixture_spec(), tool_id="unsafe_send", confirmation_policy="not_required")
        )


def test_confirmation_rejects_changed_durable_disclosure(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    _registry, task, action = _pending_send(database)
    with database.connect() as connection:
        connection.execute(
            "UPDATE external_calls SET host = 'changed.example.com' WHERE action_id = ?",
            (action.action_id,),
        )
    with pytest.raises(ValueError, match="disclosure changed"):
        tasks.confirm_action(database, task.task_id, action.action_id, trace_id="trace_test")


def test_crash_after_send_attempt_routes_ambiguity_and_never_retries(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    registry, task, action = _pending_send(database)
    tasks.confirm_action(database, task.task_id, action.action_id, trace_id="trace_test")
    tasks.record_send_attempt(database, action.action_id, trace_id="trace_test")
    recover.reconcile(database, workspace=tmp_path, registry=registry)
    current = tasks.get(database, task.task_id)
    assert current.status == "waiting_for_user"
    assert current.pending_action_id == action.action_id
    assert tasks.get_action(database, action.action_id).status == "pending"
    assert tasks.action_attempt(database, task.task_id, action.step_id) == 2
    assert any(event.type == "external_ambiguity_routed" for event in events.list_events(database))


def test_test_fixture_is_absent_from_production_registry_and_catalog():
    registry = build_registry(allowed_hosts=("send.example.com",))
    assert "mock_send" not in registry.tool_ids()
    assert all(
        item["tool_id"] != "mock_send" for item in registry.capability_catalog(allowed_tools=set())
    )


@pytest.mark.asyncio
async def test_mock_transport_send_commits_attempt_before_exactly_one_send(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    registry, task, action = _pending_send(database)
    spec = registry.get("mock_send")
    object.__setattr__(
        spec,
        "handler",
        lambda _workspace, arguments: ExternalRequest(
            "POST",
            "https://send.example.com/send",
            json_body={"recipient": arguments["recipient"], "body": arguments["body"]},
        ),
    )
    tasks.confirm_action(database, task.task_id, action.action_id, trace_id="trace_test")
    sent: list[str] = []

    def handler(request):
        sent.append(request.url.path)
        attempt_events = [
            event for event in events.list_events(database) if event.type == "send_attempt_recorded"
        ]
        assert len(attempt_events) == 1
        return httpx.Response(202, json={"accepted": True})

    gateway = ToolGateway(
        database,
        registry,
        tmp_path,
        egress=EgressExecutor(
            database,
            EgressSettings(enabled=True, allowed_hosts=("send.example.com",)),
            transport=httpx.MockTransport(handler),
            resolver=lambda _host, _port: [(None, None, None, None, ("93.184.216.34", 443))],
        ),
    )
    first = await gateway.execute(
        "mock_send",
        action.arguments,
        allowed_tools={"mock_send"},
        trace_id="trace_test",
        session_id=None,
        task_id=task.task_id,
        action_id=action.action_id,
        idempotency_key=action.idempotency_key,
    )
    second = await gateway.execute(
        "mock_send",
        action.arguments,
        allowed_tools={"mock_send"},
        trace_id="trace_test",
        session_id=None,
        task_id=task.task_id,
        action_id=action.action_id,
        idempotency_key=action.idempotency_key,
    )
    assert first.ok is True
    assert second.ok is False
    assert sent == ["/send"]
