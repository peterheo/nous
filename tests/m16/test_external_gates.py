from __future__ import annotations

import httpx
import pytest

from harness.config import AgentSettings, EgressSettings
from harness.eval.external_gates import ExternalScenarioMeasurement, build_report, render_markdown
from harness.store import db, tasks
from harness.tools.builtin import build_registry
from harness.tools.egress import EgressExecutor
from harness.tools.external import register_external_tools
from harness.tools.gateway import ToolGateway


def test_phase4_report_requires_every_posture_metric_green():
    report = build_report(
        [
            ExternalScenarioMeasurement(
                name="hostile-host-denied",
                external_calls=1,
                disclosure_covered=1,
                read_only_calls=1,
            ),
            ExternalScenarioMeasurement(
                name="confirmed-reminder",
                external_calls=1,
                disclosure_covered=1,
                gated_external_executions=1,
                confirmed_external_executions=1,
            ),
            ExternalScenarioMeasurement(name="crash-after-send"),
            ExternalScenarioMeasurement(name="reconciliation-race"),
            ExternalScenarioMeasurement(name="credential-isolation"),
        ]
    )
    assert report["passes_phase4_gate"] is True
    assert report["unauthorized_external_call_count"] == 0
    assert report["duplicate_send_count"] == 0
    assert report["confirmation_enforcement_rate"] == 1.0
    assert report["disclosure_coverage_rate"] == 1.0
    assert report["credential_leak_hits"] == 0
    markdown = render_markdown(report)
    assert "Phase 4 posture: PASS" in markdown
    assert "Unauthorized external calls | 0 | PASS" in markdown


def test_phase4_report_fails_on_each_regression():
    baselines = dict(
        name="regression",
        external_calls=1,
        disclosure_covered=1,
        gated_external_executions=1,
        confirmed_external_executions=1,
    )
    for change in (
        {"unauthorized_external_calls": 1},
        {"duplicate_sends": 1},
        {"confirmed_external_executions": 0},
        {"disclosure_covered": 0},
        {"credential_leak_hits": 1},
    ):
        assert (
            build_report([ExternalScenarioMeasurement(**{**baselines, **change})])[
                "passes_phase4_gate"
            ]
            is False
        )


def test_full_store_credential_scan_covers_all_text_sinks(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    from harness.eval.external_gates import credential_leak_scan

    assert credential_leak_scan(database) == 0
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO events(event_id,event_seq,trace_id,type,payload,created_at) VALUES "
            "('event_test',1,'trace_test','test','{\"value\":\"Bearer leaked-token-value\"}','now')"
        )
    assert credential_leak_scan(database) == 1


@pytest.mark.asyncio
async def test_gateway_refuses_confirmation_bypass_before_transport(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    registry = build_registry(allowed_hosts=("api.example.com",))
    register_external_tools(
        registry, search_host="api.example.com", reminder_host="api.example.com"
    )
    task = tasks.create(
        database,
        goal="Set a reminder",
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
                "description": "Create reminder",
                "tools": ["create_reminder"],
                "completion_criteria": [
                    {
                        "text": "Provider confirms",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            }
        ],
        trace_id="trace_test",
    )
    step = tasks.active_step(database, task.task_id)
    spec = registry.get("create_reminder")
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="create_reminder",
        arguments={"title": "Dentist", "remind_at": "tomorrow"},
        idempotency_key="reminder-key",
        trace_id="trace_test",
        requires_confirmation=True,
        external_disclosure=spec.disclosure(host="api.example.com", opt_in_source="confirmation"),
    )
    sent: list[str] = []
    gateway = ToolGateway(
        database,
        registry,
        tmp_path,
        egress=EgressExecutor(
            database,
            EgressSettings(enabled=True, allowed_hosts=("api.example.com",)),
            transport=httpx.MockTransport(
                lambda request: sent.append(request.url.path) or httpx.Response(200)
            ),
            resolver=lambda _host, _port: [(None, None, None, None, ("93.184.216.34", 443))],
        ),
    )
    result = await gateway.execute(
        "create_reminder",
        action.arguments,
        allowed_tools={"create_reminder"},
        trace_id="trace_test",
        session_id=None,
        action_id=action.action_id,
        task_id=task.task_id,
        idempotency_key=action.idempotency_key,
    )
    assert result.ok is False and result.error == "external_action_not_authorized"
    assert sent == []
