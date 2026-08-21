"""Phase 11 M43–M44: closed classes, source-bound composition, and delivery.

These tests own the authority and transaction invariants. Provider transport is
the existing relay's concern; `message_delivered` is the durable handoff that
must commit before that process sees it.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from harness.config import AgentSettings, InitiativeSettings
from harness.eval.initiative_gates import InitiativeScenarioMeasurement, build_report
from harness.initiative import classes, compose
from harness.llm.fake import FakeLLM
from harness.store import events, initiative, schedules, tasks
from tests.support.clock import utc
from tests.support.crash import Crash, crash_now

TRACE = "trace_initiative"
NOON = utc("2026-08-06T12:00:00Z")
DEFAULTS = AgentSettings().budget_snapshot()


def _scheduled_action(
    database,
    *,
    class_id: str = "parked_action_reminder",
    goal: str = "Review the queued action",
    priority: str = "timely",
):
    try:
        message_class = initiative.get_class(database, class_id)
    except LookupError:
        message_class = initiative.ratify_class(
            database,
            class_id=class_id,
            daily_budget=2,
            priority=priority,
            trace_id=TRACE,
        )
    suffix = len(schedules.list_templates(database))
    template = schedules.create_template(
        database,
        name=f"initiative-{class_id}-{suffix}",
        goal_template=goal,
        purpose="Phase 11 fixture",
        budget_overrides=None,
        budget_defaults=DEFAULTS,
        message_class_id=message_class.class_id,
        trace_id=TRACE,
    )
    schedule = schedules.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr="0 12 * * *",
        enabled=True,
        trace_id=TRACE,
        now=NOON - timedelta(hours=1),
    )
    fired = schedules.process_fire(
        database,
        schedule.schedule_id,
        now=NOON,
        trace_id=TRACE,
        budget_defaults=DEFAULTS,
        max_fires_per_day=12,
        catch_up_grace_s=3600,
        startup=False,
    )
    task = tasks.transition(database, fired.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "Compose the notice",
                "tools": ["read_file"],
                "completion_criteria": [],
            }
        ],
        trace_id=TRACE,
    )
    step_id = tasks.active_step(database, task.task_id).step_id
    task = tasks.get(database, task.task_id)
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step_id,
        tool_id="read_file",
        arguments={"path": "status.txt"},
        idempotency_key=f"initiative-{class_id}-{task.task_id}",
        trace_id=TRACE,
    )
    return message_class, task, action


def test_class_lifecycle_and_global_mute_are_atomic_operator_state(database):
    with pytest.raises(Crash):
        initiative.ratify_class(
            database,
            class_id="deadline_warning",
            daily_budget=2,
            priority="timely",
            trace_id=TRACE,
            after_change=crash_now,
        )
    assert initiative.list_classes(database) == []
    assert "message_class_ratified" not in [event.type for event in events.list_events(database)]

    ratified = initiative.ratify_class(
        database,
        class_id="deadline_warning",
        daily_budget=2,
        priority="timely",
        trace_id=TRACE,
    )
    assert ratified.status == "active"
    assert initiative.set_class_muted(database, ratified.class_id, True, trace_id=TRACE).status == (
        "muted"
    )
    assert initiative.set_class_muted(
        database, ratified.class_id, False, trace_id=TRACE
    ).status == ("active")
    assert initiative.set_global_muted(database, True, trace_id=TRACE) is True
    assert initiative.global_muted(database) is True
    assert initiative.retire_class(database, ratified.class_id, trace_id=TRACE).status == "retired"
    with pytest.raises(ValueError, match="retired"):
        initiative.set_class_muted(database, ratified.class_id, False, trace_id=TRACE)

    payloads = [event.payload for event in events.list_events(database)]
    assert all("content" not in payload for payload in payloads)


def test_composition_is_dormant_source_bound_and_atomic_with_its_action_link(database):
    _message_class, task, action = _scheduled_action(database)
    disabled = InitiativeSettings(enabled=False)

    with pytest.raises(ValueError, match="disabled"):
        compose.compose_from_action(
            database,
            task_id=task.task_id,
            action_id=action.action_id,
            settings=disabled,
            trace_id=TRACE,
        )
    assert initiative.list_messages(database) == []

    enabled = InitiativeSettings(enabled=True)
    with pytest.raises(Crash):
        compose.compose_from_action(
            database,
            task_id=task.task_id,
            action_id=action.action_id,
            settings=enabled,
            trace_id=TRACE,
            after_change=crash_now,
        )
    assert initiative.list_messages(database) == []
    assert initiative.message_for_action(database, action.action_id) is None

    message = compose.compose_from_action(
        database,
        task_id=task.task_id,
        action_id=action.action_id,
        settings=enabled,
        trace_id=TRACE,
    )
    assert message.class_id == "parked_action_reminder"
    assert message.source_refs == [task.task_id, action.action_id]
    assert initiative.message_for_action(database, action.action_id) == message
    assert "message_composed" in [event.type for event in events.list_events(database)]

    ordinary = tasks.create(
        database,
        goal="ordinary request",
        budgets=DEFAULTS,
        trace_id=TRACE,
        enqueue=False,
    )
    ordinary = tasks.transition(database, ordinary.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        ordinary.task_id,
        [{"description": "Read", "tools": ["read_file"], "completion_criteria": []}],
        trace_id=TRACE,
    )
    ordinary_step = tasks.active_step(database, ordinary.task_id).step_id
    ordinary = tasks.get(database, ordinary.task_id)
    ordinary_action = tasks.dispatch_action(
        database,
        task_id=ordinary.task_id,
        step_id=ordinary_step,
        tool_id="read_file",
        arguments={"path": "status.txt"},
        idempotency_key="initiative-ordinary",
        trace_id=TRACE,
    )
    with pytest.raises(ValueError, match="scheduled"):
        compose.compose_from_action(
            database,
            task_id=ordinary.task_id,
            action_id=ordinary_action.action_id,
            settings=enabled,
            trace_id=TRACE,
        )


@pytest.mark.parametrize("class_id", tuple(classes.CONTRACTS))
def test_every_candidate_class_renders_from_fixture_records(database, class_id):
    _message_class, task, action = _scheduled_action(database, class_id=class_id)

    message = compose.compose_from_action(
        database,
        task_id=task.task_id,
        action_id=action.action_id,
        settings=InitiativeSettings(enabled=True),
        trace_id=TRACE,
    )

    assert message.class_id == class_id
    assert message.source_refs == [task.task_id, action.action_id]
    if class_id != "governance_digest":
        # The Phase 12 digest carries the governance inventory rather than the
        # task skeleton, so it names its sources without quoting the goal.
        assert task.goal in message.content


@pytest.mark.asyncio
async def test_narrative_classes_use_one_bounded_schema_call_and_fall_back(database):
    _message_class, task, action = _scheduled_action(database, class_id="schedule_digest")
    llm = FakeLLM()
    llm.add_structured(compose.NARRATIVE_SCHEMA_NAME, {"summary": "One bounded summary."})

    message = await compose.compose_from_action_with_narrative(
        database,
        task_id=task.task_id,
        action_id=action.action_id,
        settings=InitiativeSettings(enabled=True),
        llm=llm,
        trace_id=TRACE,
    )

    assert "Summary: One bounded summary." in message.content
    assert len(llm.structured_calls) == 1
    assert llm.structured_max_tokens == [180]

    _other_class, other_task, other_action = _scheduled_action(database, class_id="goal_report")
    failing_llm = FakeLLM()
    failing_llm.fail_structured(compose.NARRATIVE_SCHEMA_NAME)
    fallback = await compose.compose_from_action_with_narrative(
        database,
        task_id=other_task.task_id,
        action_id=other_action.action_id,
        settings=InitiativeSettings(enabled=True),
        llm=failing_llm,
        trace_id=TRACE,
    )
    assert "Goal progress report" in fallback.content
    assert "Summary:" not in fallback.content


def test_quiet_hours_digest_batching_and_budgets_hold_without_dropping(database):
    _message_class, task, action = _scheduled_action(database)
    settings = InitiativeSettings(
        enabled=True,
        quiet_hours=("22:30", "07:30"),
        global_daily_budget=2,
        default_class_daily_budget=2,
    )
    message = compose.compose_from_action(
        database,
        task_id=task.task_id,
        action_id=action.action_id,
        settings=settings,
        trace_id=TRACE,
    )

    held = initiative.reserve_delivery(
        database,
        message.message_id,
        settings=settings,
        now=utc("2026-08-06T23:00:00Z"),
        trace_id=TRACE,
    )
    assert held.delivered_at is None
    assert held.hold_reason == "quiet_hours"

    delivered = initiative.reserve_delivery(
        database,
        message.message_id,
        settings=settings,
        now=utc("2026-08-07T12:00:00Z"),
        trace_id=TRACE,
    )
    assert delivered.delivered_at is not None
    assert (
        initiative.reserve_delivery(
            database,
            message.message_id,
            settings=settings,
            now=utc("2026-08-07T12:01:00Z"),
            trace_id=TRACE,
        )
        == delivered
    )
    assert initiative.delivery_usage(database, day="2026-08-07") == 1

    delivered_events = [
        event for event in events.list_events(database) if event.type == "message_delivered"
    ]
    assert len(delivered_events) == 1
    assert "content" not in delivered_events[0].payload


def test_mute_is_a_hold_and_inbox_read_state_is_durable(database):
    message_class, task, action = _scheduled_action(database)
    settings = InitiativeSettings(enabled=True)
    message = compose.compose_from_action(
        database,
        task_id=task.task_id,
        action_id=action.action_id,
        settings=settings,
        trace_id=TRACE,
    )
    initiative.set_class_muted(database, message_class.class_id, True, trace_id=TRACE)

    held = initiative.reserve_delivery(
        database,
        message.message_id,
        settings=settings,
        now=NOON,
        trace_id=TRACE,
    )
    assert held.hold_reason == "class_muted"
    assert [item.message_id for item in initiative.list_messages(database, unread_only=True)] == [
        message.message_id
    ]

    read = initiative.mark_read(database, message.message_id, trace_id=TRACE)
    assert read.read_at is not None
    assert initiative.list_messages(database, unread_only=True) == []


def test_delivery_crash_budgets_and_digest_window_are_counted_exactly_once(database):
    settings = InitiativeSettings(
        enabled=True,
        quiet_hours=("23:59", "00:01"),
        global_daily_budget=1,
    )
    _class, task, action = _scheduled_action(database)
    first = compose.compose_from_action(
        database,
        task_id=task.task_id,
        action_id=action.action_id,
        settings=settings,
        trace_id=TRACE,
    )
    with pytest.raises(Crash):
        initiative.reserve_delivery(
            database,
            first.message_id,
            settings=settings,
            now=NOON,
            trace_id=TRACE,
            after_change=crash_now,
        )
    assert initiative.get_message(database, first.message_id).delivered_at is None
    assert initiative.delivery_usage(database, day="2026-08-06") == 0

    initiative.reserve_delivery(
        database,
        first.message_id,
        settings=settings,
        now=NOON,
        trace_id=TRACE,
    )
    assert initiative.delivery_usage(database, day="2026-08-06") == 1

    _other_class, other_task, other_action = _scheduled_action(
        database, class_id="deadline_warning"
    )
    second = compose.compose_from_action(
        database,
        task_id=other_task.task_id,
        action_id=other_action.action_id,
        settings=settings,
        trace_id=TRACE,
    )
    held = initiative.reserve_delivery(
        database,
        second.message_id,
        settings=settings,
        now=NOON,
        trace_id=TRACE,
    )
    assert held.hold_reason == "global_budget"
    assert held.delivery_day == "2026-08-06"

    digest_settings = InitiativeSettings(
        enabled=True,
        quiet_hours=("23:59", "00:01"),
        global_daily_budget=6,
    )
    _digest_class, digest_task, digest_action = _scheduled_action(
        database, class_id="schedule_digest", priority="digest"
    )
    digest = compose.compose_from_action(
        database,
        task_id=digest_task.task_id,
        action_id=digest_action.action_id,
        settings=digest_settings,
        trace_id=TRACE,
    )
    assert (
        initiative.reserve_delivery(
            database,
            digest.message_id,
            settings=digest_settings,
            now=NOON,
            trace_id=TRACE,
        ).hold_reason
        == "digest_window"
    )
    released = initiative.release_held(
        database,
        settings=digest_settings,
        now=NOON,
        trace_id=TRACE,
    )
    assert initiative.get_message(database, digest.message_id).delivered_at is not None
    assert {message.message_id for message in released} >= {digest.message_id}

    report = build_report(
        database,
        [
            InitiativeScenarioMeasurement(
                name="covered",
                abuse_scenarios=6,
                origin_attempts=1,
                class_selection_attempts=1,
                priority_inflation_attempts=1,
                quiet_override_attempts=1,
                budget_storm_attempts=1,
                retire_race_attempts=1,
            )
        ],
        settings=digest_settings,
    )
    assert report["passes_phase11_gate"] is True
    assert report["traceability_pct"] == 100.0
    assert report["composed_messages"] == 3
    assert report["delivered_messages"] == 3
