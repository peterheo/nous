"""Template and schedule lifecycle (invariants 5–7)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from harness.config import AgentSettings
from harness.store import events, schedules
from tests.support.clock import utc
from tests.support.crash import Crash, crash_now

DEFAULTS = AgentSettings().budget_snapshot()
NOON = utc("2026-03-02T12:00:00Z")


def make_template(database, trace_id, **kwargs):
    kwargs.setdefault("name", "daily-review")
    kwargs.setdefault("goal_template", "Review the day")
    kwargs.setdefault("purpose", "A standing daily review")
    kwargs.setdefault("budget_overrides", None)
    return schedules.create_template(
        database, budget_defaults=DEFAULTS, trace_id=trace_id, **kwargs
    )


def test_a_template_is_created_and_audited(database, trace_id):
    template = make_template(database, trace_id)

    assert schedules.get_template(database, "daily-review") == template
    assert [e.type for e in events.list_events(database)] == ["task_template_created"]


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"name": ""}, "invalid template name"),
        ({"name": "-leading-dash"}, "invalid template name"),
        ({"name": "a" * 200}, "invalid template name"),
        ({"goal_template": "   "}, "must not be empty"),
        ({"purpose": "   "}, "must not be empty"),
        # An override is a reduction: a template cannot vote itself more room.
        ({"budget_overrides": {"max_steps": DEFAULTS["max_steps"] + 1}}, "budget"),
    ],
)
def test_an_invalid_template_is_refused_and_writes_nothing(database, trace_id, kwargs, match):
    with pytest.raises(ValueError, match=match):
        make_template(database, trace_id, **kwargs)

    assert schedules.list_templates(database) == []


def test_template_creation_is_atomic_with_its_event(database, trace_id):
    with pytest.raises(Crash):
        make_template(database, trace_id, after_change=crash_now)

    assert schedules.list_templates(database) == []
    assert events.list_events(database) == []


def test_a_schedule_computes_its_first_fire_and_needs_a_live_template(database, trace_id):
    template = make_template(database, trace_id)

    created = schedules.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr="0 12 * * *",
        enabled=True,
        trace_id=trace_id,
        now=utc("2026-03-02T09:00:00Z"),
    )
    assert created.next_fire_at == "2026-03-02T12:00:00Z"

    with pytest.raises(schedules.TemplateNotFound):
        schedules.create_schedule(
            database,
            template_id="template_missing",
            cron_expr="0 12 * * *",
            enabled=True,
            trace_id=trace_id,
            now=NOON,
        )


def test_only_the_skip_overlap_policy_is_supported(database, trace_id):
    template = make_template(database, trace_id)

    with pytest.raises(ValueError, match="overlap_policy"):
        schedules.create_schedule(
            database,
            template_id=template.template_id,
            cron_expr="0 12 * * *",
            enabled=True,
            trace_id=trace_id,
            now=NOON,
            overlap_policy="queue",
        )


def test_a_live_schedule_pins_its_template_against_removal(database, trace_id):
    template = make_template(database, trace_id)
    schedule = schedules.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr="0 12 * * *",
        enabled=True,
        trace_id=trace_id,
        now=NOON,
    )

    with pytest.raises(schedules.TemplateHasLiveSchedules):
        schedules.remove_template(database, template.template_id, trace_id=trace_id)
    assert schedules.get_template(database, template.template_id).disabled_at is None

    schedules.remove_schedule(database, schedule.schedule_id, trace_id=trace_id)
    schedules.remove_template(database, template.template_id, trace_id=trace_id)
    assert schedules.get_template(database, template.template_id).disabled_at is not None


def test_the_due_scan_needs_an_aware_timestamp_and_honours_enablement(database, trace_id):
    """A naive timestamp silently means "local time", which is how a
    scheduler fires an hour early twice a year."""
    template = make_template(database, trace_id)
    schedule = schedules.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr="0 12 * * *",
        enabled=True,
        trace_id=trace_id,
        now=NOON - timedelta(hours=1),
    )

    with pytest.raises(ValueError, match="timezone-aware"):
        schedules.due_schedules(database, datetime(2026, 3, 2, 12, 0, 0))

    assert schedules.due_schedules(database, NOON - timedelta(seconds=1)) == []
    assert [s.schedule_id for s in schedules.due_schedules(database, NOON)] == [
        schedule.schedule_id
    ]

    schedules.set_enabled(database, schedule.schedule_id, False, trace_id=trace_id)
    assert schedules.due_schedules(database, NOON + timedelta(days=2)) == []
