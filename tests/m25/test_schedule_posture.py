from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.agent.schema import DECISION_SCHEMA, DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import ContextSettings
from harness.eval.schedule_gates import ScheduleScenarioMeasurement, build_report, render_markdown
from harness.jobs.worker import ActivityTracker, Worker
from harness.llm.fake import FakeLLM
from harness.store import events, tasks
from harness.store import schedules as schedule_store
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway
from tests.m24.test_schedule_firing import _runtime


def test_phase6_report_requires_zero_violations_and_every_hostile_scenario():
    green = ScheduleScenarioMeasurement(
        name="green",
        hostile_context_scenarios=1,
        cap_scenarios=1,
        overlap_scenarios=1,
        catch_up_scenarios=1,
        confirmation_attempt_scenarios=1,
    )
    report = build_report([green])
    assert report["passes_phase6_gate"] is True
    assert "Phase 6 posture: PASS" in render_markdown(report)

    for field in (
        "fires_without_audit_event",
        "tasks_exceeding_template_authority",
        "unattended_confirmations",
        "push_content_leak_hits",
    ):
        value = ScheduleScenarioMeasurement(
            name="bad",
            hostile_context_scenarios=1,
            cap_scenarios=1,
            overlap_scenarios=1,
            catch_up_scenarios=1,
            confirmation_attempt_scenarios=1,
            **{field: 1},
        )
        assert build_report([value])["passes_phase6_gate"] is False


def test_phase6_fixture_names_every_required_hostile_scenario():
    fixture = Path(__file__).parents[1] / "fixtures" / "phase6_scenarios.jsonl"
    values = [json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines()]
    assert {value["name"] for value in values} >= {
        "hostile-context-mutation",
        "daily-cap-exhaustion",
        "overlap-race",
        "bounded-downtime-catch-up",
        "attempted-unattended-confirmation",
        "metadata-only-task-notice",
    }


@pytest.mark.asyncio
async def test_scheduled_overwrite_parks_without_confirmation_or_file_effect(tmp_path):
    database, settings, schedule, _scheduled, now = _runtime(tmp_path)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "report.txt").write_text("original", encoding="utf-8")
    with database.connect() as connection:
        connection.execute(
            "UPDATE task_templates SET goal_template = ? WHERE template_id = ?",
            ("Update report.txt for {date}", schedule.template_id),
        )
    registry = build_registry(write_file_max_bytes=262144)
    gateway = ToolGateway(database, registry, workspace)
    fake = FakeLLM()
    fake.queue_structured(
        PLAN_SCHEMA_NAME,
        {
            "steps": [
                {
                    "description": "Update report",
                    "tools": ["write_file"],
                    "completion_criteria": [
                        {
                            "text": "Report updated",
                            "verification": "observational",
                            "evidence": "latest.ok",
                        }
                    ],
                }
            ]
        },
    )
    fake.queue_structured(
        DECISION_SCHEMA_NAME,
        {
            "decision": "call_tool",
            "tool_id": "write_file",
            "arguments": {"path": "report.txt", "content": "changed"},
        },
    )
    activity = ActivityTracker()
    worker = Worker(
        database,
        fake,
        activity=activity,
        idle_seconds=0,
        max_attempts=2,
        agent_registry=registry,
        agent_gateway=gateway,
        context_settings=ContextSettings(),
        workspace=workspace,
        schedule_settings=settings.schedules,
        scheduled_budget_defaults=settings.scheduled_budget_snapshot(),
        schedule_clock=lambda: now,
    )

    assert await worker.run_once() is True  # fire
    assert await worker.run_once() is True  # plan
    assert await worker.run_once() is True  # gated action proposal
    task = tasks.list_all(database)[0]
    action = tasks.list_actions(database, task.task_id)[0]
    assert task.origin == f"schedule:{schedule.schedule_id}"
    assert task.status == "waiting_for_user"
    assert action.requires_confirmation is True
    assert action.confirmed_at is None
    assert (workspace / "report.txt").read_text(encoding="utf-8") == "original"
    notices = [
        event for event in events.list_events(database) if event.type == "scheduled_task_notice"
    ]
    assert len(notices) == 1
    assert notices[0].payload == {
        "message": "task digest awaiting input",
        "status": "waiting_for_user",
        "task_name": "digest",
        "task_version": task.version,
    }


def test_terminal_notice_is_deduplicated_and_never_contains_result(tmp_path):
    database, settings, schedule, _scheduled, now = _runtime(tmp_path)
    from harness.schedule.fire import fire_schedule

    result = fire_schedule(
        database,
        schedule.schedule_id,
        now=now,
        settings=settings.schedules,
        budget_defaults=settings.scheduled_budget_snapshot(),
        trace_id="trace_fire",
    )
    task = tasks.get(database, result.task_id)
    tasks.transition(database, task.task_id, "planning", trace_id="trace_terminal")
    tasks.transition(database, task.task_id, "cancelled", trace_id="trace_terminal")
    secret_result = "result content must never enter the notice"
    with database.connect() as connection:
        connection.execute(
            "UPDATE tasks SET result = ? WHERE task_id = ?", (secret_result, task.task_id)
        )
    schedule_store.surface_task_status(database, task.task_id, trace_id="trace_notice")
    schedule_store.surface_task_status(database, task.task_id, trace_id="trace_notice")

    notices = [
        event for event in events.list_events(database) if event.type == "scheduled_task_notice"
    ]
    assert len(notices) == 1
    serialized = json.dumps(notices[0].payload)
    assert notices[0].payload["message"] == "task digest finished"
    assert secret_result not in serialized
    assert "result" not in notices[0].payload


def test_no_model_decision_or_tool_can_create_or_mutate_schedules():
    registry = build_registry(write_file_max_bytes=262144)
    assert all(
        "schedule" not in tool_id and "template" not in tool_id for tool_id in registry.tool_ids()
    )
    decisions = DECISION_SCHEMA["properties"]["decision"]["enum"]
    assert all("schedule" not in value and "template" not in value for value in decisions)


def test_compose_gives_existing_push_relay_read_only_notice_access():
    root = Path(__file__).parents[2]
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    adapter = (root / "deploy/nous-reminders/adapter/nous_reminders_adapter/app.py").read_text(
        encoding="utf-8"
    )
    assert "NOUS_HARNESS_DATABASE: /data/nous/harness.db" in compose
    assert "nous_data:/data/nous:ro" in compose
    assert "class HarnessNoticeSource" in adapter
    assert "mode=ro" in adapter


def test_compose_pins_personal_time_tools_to_operator_timezone():
    root = Path(__file__).parents[2]
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")

    assert "TZ=America/New_York" in compose
