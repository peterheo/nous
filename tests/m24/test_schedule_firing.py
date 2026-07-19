from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings, ScheduleSettings, Settings
from harness.jobs.worker import ActivityTracker, Worker
from harness.llm.fake import FakeLLM
from harness.schedule.fire import fire_schedule, recover_startup, run_due_once
from harness.store import db, events, tasks
from harness.store import schedules as schedule_store
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway


def _runtime(tmp_path, *, cron="* * * * *", now=None, enabled=True):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    settings = Settings(agent=AgentSettings(enabled=True), schedules=ScheduleSettings(enabled=True))
    template = schedule_store.create_template(
        database,
        name="digest",
        goal_template="Digest {date}; compare {yesterday}",
        purpose="daily review",
        budget_overrides={"max_steps": 4},
        budget_defaults=settings.scheduled_budget_snapshot(),
        trace_id="trace_setup",
    )
    clock = now or datetime.now(UTC).replace(second=0, microsecond=0)
    schedule = schedule_store.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr=cron,
        enabled=enabled,
        trace_id="trace_setup",
        now=clock - timedelta(minutes=2),
    )
    scheduled = clock - timedelta(minutes=1)
    with database.connect() as connection:
        connection.execute(
            "UPDATE schedules SET next_fire_at = ? WHERE schedule_id = ?",
            (scheduled.isoformat().replace("+00:00", "Z"), schedule.schedule_id),
        )
    return database, settings, schedule, scheduled, clock


def _fire_events(database):
    return [event for event in events.list_events(database) if event.type == "schedule_fired"]


def test_exactly_once_across_before_and_after_commit_crash_matrix(tmp_path):
    database, settings, schedule, scheduled, now = _runtime(tmp_path)

    def crash_before(_connection):
        raise RuntimeError("before commit")

    with pytest.raises(RuntimeError, match="before commit"):
        fire_schedule(
            database,
            schedule.schedule_id,
            now=now,
            settings=settings.schedules,
            budget_defaults=settings.scheduled_budget_snapshot(),
            trace_id="trace_before",
            after_change=crash_before,
        )
    assert tasks.list_all(database) == []
    assert schedule_store.get_schedule(
        database, schedule.schedule_id
    ).next_fire_at == scheduled.isoformat().replace("+00:00", "Z")
    assert _fire_events(database) == []

    def crash_after():
        raise RuntimeError("after commit")

    with pytest.raises(RuntimeError, match="after commit"):
        fire_schedule(
            database,
            schedule.schedule_id,
            now=now,
            settings=settings.schedules,
            budget_defaults=settings.scheduled_budget_snapshot(),
            trace_id="trace_after",
            after_commit=crash_after,
        )
    assert len(tasks.list_all(database)) == 1
    assert len(_fire_events(database)) == 1

    assert (
        run_due_once(
            database,
            now=now,
            settings=settings.schedules,
            budget_defaults=settings.scheduled_budget_snapshot(),
        )
        is None
    )
    assert len(tasks.list_all(database)) == 1


def test_startup_catch_up_is_bounded_idempotent_and_uses_scheduled_date(tmp_path):
    now = datetime(2026, 7, 18, 0, 30, tzinfo=UTC)
    database, settings, schedule, scheduled, _clock = _runtime(tmp_path, now=now)

    def crash(_connection):
        raise RuntimeError("mid catch-up")

    with pytest.raises(RuntimeError, match="mid catch-up"):
        recover_startup(
            database,
            now=now,
            settings=settings.schedules,
            budget_defaults=settings.scheduled_budget_snapshot(),
            after_change=crash,
        )
    assert tasks.list_all(database) == []

    results = recover_startup(
        database,
        now=now,
        settings=settings.schedules,
        budget_defaults=settings.scheduled_budget_snapshot(),
    )
    assert [result.status for result in results] == ["fired"]
    task = tasks.list_all(database)[0]
    assert task.goal == "Digest 2026-07-18; compare 2026-07-17"
    assert task.origin == f"schedule:{schedule.schedule_id}"
    assert schedule_store.get_schedule(
        database, schedule.schedule_id
    ).next_fire_at > now.isoformat().replace("+00:00", "Z")
    assert (
        recover_startup(
            database,
            now=now,
            settings=settings.schedules,
            budget_defaults=settings.scheduled_budget_snapshot(),
        )
        == []
    )
    assert _fire_events(database)[0].payload[
        "scheduled_fire_time"
    ] == scheduled.isoformat().replace("+00:00", "Z")


def test_old_startup_miss_emits_event_advances_and_does_not_fire(tmp_path):
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    database, settings, schedule, _scheduled, _clock = _runtime(tmp_path, now=now)
    old = now - timedelta(seconds=settings.schedules.catch_up_grace_s + 60)
    with database.connect() as connection:
        connection.execute(
            "UPDATE schedules SET next_fire_at = ? WHERE schedule_id = ?",
            (old.isoformat().replace("+00:00", "Z"), schedule.schedule_id),
        )

    result = recover_startup(
        database,
        now=now,
        settings=settings.schedules,
        budget_defaults=settings.scheduled_budget_snapshot(),
    )[0]
    assert result.status == "missed"
    assert tasks.list_all(database) == []
    assert events.list_events(database)[-1].type == "schedule_missed"
    assert result.next_fire_at > now.isoformat().replace("+00:00", "Z")


def test_overlap_skip_and_global_cap_emit_events_and_advance(tmp_path):
    database, settings, first, _scheduled, now = _runtime(tmp_path)
    fired = fire_schedule(
        database,
        first.schedule_id,
        now=now,
        settings=settings.schedules,
        budget_defaults=settings.scheduled_budget_snapshot(),
        trace_id="trace_first",
    )
    with database.connect() as connection:
        connection.execute(
            "UPDATE schedules SET next_fire_at = ? WHERE schedule_id = ?",
            (now.isoformat().replace("+00:00", "Z"), first.schedule_id),
        )
    skipped = fire_schedule(
        database,
        first.schedule_id,
        now=now,
        settings=settings.schedules,
        budget_defaults=settings.scheduled_budget_snapshot(),
        trace_id="trace_overlap",
    )
    assert skipped.status == "overlap"
    assert skipped.next_fire_at > now.isoformat().replace("+00:00", "Z")
    assert any(event.type == "schedule_skipped_overlap" for event in events.list_events(database))

    template = schedule_store.list_templates(database)[0]
    second = schedule_store.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr="* * * * *",
        enabled=True,
        trace_id="trace_setup_two",
        now=now - timedelta(minutes=2),
    )
    with database.connect() as connection:
        connection.execute(
            "UPDATE schedules SET next_fire_at = ? WHERE schedule_id = ?",
            (now.isoformat().replace("+00:00", "Z"), second.schedule_id),
        )
    capped_settings = ScheduleSettings(enabled=True, max_fires_per_day=1)
    capped = fire_schedule(
        database,
        second.schedule_id,
        now=now,
        settings=capped_settings,
        budget_defaults=settings.scheduled_budget_snapshot(),
        trace_id="trace_cap",
    )
    assert fired.status == "fired"
    assert capped.status == "capped"
    assert capped.next_fire_at > now.isoformat().replace("+00:00", "Z")
    assert any(event.type == "schedule_capped" for event in events.list_events(database))
    assert len(tasks.list_all(database)) == 1


@pytest.mark.asyncio
async def test_worker_fires_and_runs_fake_digest_with_origin_without_delaying_chat(tmp_path):
    database, settings, schedule, _scheduled, now = _runtime(tmp_path)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    gateway = ToolGateway(database, registry, workspace)
    fake = FakeLLM()
    fake.queue_structured(
        PLAN_SCHEMA_NAME,
        {
            "steps": [
                {
                    "description": "Produce digest",
                    "tools": [],
                    "completion_criteria": [
                        {"text": "Digest produced", "verification": "asserted"}
                    ],
                }
            ]
        },
    )
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [{"decision": "complete_step"}, {"decision": "finish", "result": "Daily digest ready."}],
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

    activity.chat_started()
    assert await worker.run_once() is False
    assert tasks.list_all(database) == []
    assert fake.structured_calls == []
    activity.chat_finished()

    assert await worker.run_once() is True
    created = tasks.list_all(database)[0]
    assert created.status == "queued"
    assert created.origin == f"schedule:{schedule.schedule_id}"
    assert fake.structured_calls == []
    for _ in range(3):
        assert await worker.run_once() is True
    completed = tasks.get(database, created.task_id)
    assert completed.status == "completed"
    assert completed.result == "Daily digest ready."


def test_disabled_schedule_master_never_scans_or_fires(tmp_path):
    database, settings, _schedule, _scheduled, now = _runtime(tmp_path)
    assert (
        run_due_once(
            database,
            now=now,
            settings=ScheduleSettings(enabled=False),
            budget_defaults=settings.scheduled_budget_snapshot(),
        )
        is None
    )
    assert tasks.list_all(database) == []
