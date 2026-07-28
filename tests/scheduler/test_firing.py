"""The firing decision (invariants 1–4).

Exactly-once firing and bounded catch-up are the core invariants. Every test
drives a fake clock; a ``sleep`` in this directory is a defect.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from harness.config import AgentSettings, Settings
from harness.store import events, schedules, tasks
from tests.support.clock import utc
from tests.support.crash import Crash, crash_now

DEFAULTS = AgentSettings().budget_snapshot()
NOON = utc("2026-03-02T12:00:00Z")
FIRE_ARGS = {
    "budget_defaults": DEFAULTS,
    "max_fires_per_day": Settings().schedules.max_fires_per_day,
    "catch_up_grace_s": Settings().schedules.catch_up_grace_s,
    "startup": False,
}


@pytest.fixture
def template(database, trace_id):
    return schedules.create_template(
        database,
        name="daily-review",
        goal_template="Review the day",
        purpose="A standing daily review",
        budget_overrides=None,
        budget_defaults=DEFAULTS,
        trace_id=trace_id,
    )


@pytest.fixture
def schedule(database, template, trace_id):
    return schedules.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr="0 12 * * *",
        enabled=True,
        trace_id=trace_id,
        now=NOON - timedelta(hours=1),
    )


def fire(database, schedule_id, trace_id, *, now=NOON, **overrides):
    return schedules.process_fire(
        database, schedule_id, now=now, trace_id=trace_id, **{**FIRE_ARGS, **overrides}
    )


def rewind(database, schedule_id, moment="2026-03-02T12:00:00Z"):
    with database.connect() as connection:
        connection.execute(
            "UPDATE schedules SET next_fire_at = ? WHERE schedule_id = ?", (moment, schedule_id)
        )


# --------------------------------------------------------------------------
# Outcomes
# --------------------------------------------------------------------------


def test_a_normal_fire_originates_exactly_one_task_and_advances(database, schedule, trace_id):
    result = fire(database, schedule.schedule_id, trace_id)

    assert result.status == "fired"
    assert result.next_fire_at == "2026-03-03T12:00:00Z"
    assert tasks.get(database, result.task_id).origin == f"schedule:{schedule.schedule_id}"
    assert len([e for e in events.list_events(database) if e.type == "schedule_fired"]) == 1


def test_a_duplicate_invocation_for_one_slot_does_not_fire_twice(database, schedule, trace_id):
    """Exactly-once. A second scheduler process, a retry, or a replayed job
    must not originate a second task for one scheduled instant."""
    first = fire(database, schedule.schedule_id, trace_id)
    rewind(database, schedule.schedule_id, first.scheduled_fire_time)

    second = fire(database, schedule.schedule_id, trace_id)

    assert second.status == "duplicate"
    assert second.task_id == first.task_id
    assert len(tasks.list_all(database)) == 1
    assert len([e for e in events.list_events(database) if e.type == "schedule_fired"]) == 1


def test_a_fire_is_atomic_with_the_task_it_originates(database, schedule, trace_id):
    with pytest.raises(Crash):
        fire(database, schedule.schedule_id, trace_id, after_change=crash_now)

    assert tasks.list_all(database) == []
    assert not [e for e in events.list_events(database) if e.type == "schedule_fired"]
    assert schedules.get_schedule(database, schedule.schedule_id).next_fire_at == (
        "2026-03-02T12:00:00Z"
    )


def test_an_overlapping_previous_run_skips_rather_than_stacking(database, schedule, trace_id):
    first = fire(database, schedule.schedule_id, trace_id)

    second = fire(database, schedule.schedule_id, trace_id, now=NOON + timedelta(days=1))

    assert second.status == "overlap"
    assert second.task_id is None
    assert len(tasks.list_all(database)) == 1

    tasks.force_expire(database, first.task_id, trace_id=trace_id, result="done")
    third = fire(database, schedule.schedule_id, trace_id, now=NOON + timedelta(days=2))
    assert third.status == "fired"


def test_the_daily_cap_suppresses_further_fires_and_says_so(database, schedule, trace_id):
    result = fire(database, schedule.schedule_id, trace_id, max_fires_per_day=0)

    assert result.status == "capped"
    assert result.task_id is None
    assert tasks.list_all(database) == []
    assert [e for e in events.list_events(database) if e.type == "schedule_capped"]


@pytest.mark.parametrize(
    ("setup", "match"),
    [("disable", "not enabled"), ("early", "not due")],
)
def test_a_schedule_that_should_not_fire_refuses(database, schedule, trace_id, setup, match):
    now = NOON
    if setup == "disable":
        schedules.set_enabled(database, schedule.schedule_id, False, trace_id=trace_id)
    else:
        now = NOON - timedelta(seconds=1)

    with pytest.raises(ValueError, match=match):
        fire(database, schedule.schedule_id, trace_id, now=now)

    assert tasks.list_all(database) == []


def test_an_unknown_schedule_is_a_lookup_error(database, trace_id):
    with pytest.raises(schedules.ScheduleNotFound):
        fire(database, "schedule_missing", trace_id)


# --------------------------------------------------------------------------
# Catch-up and clock movement
# --------------------------------------------------------------------------


def test_a_recent_missed_fire_is_caught_up_at_startup(database, schedule, trace_id):
    """The machine was briefly down. Inside the grace window, run it."""
    result = fire(
        database, schedule.schedule_id, trace_id, now=NOON + timedelta(minutes=30), startup=True
    )

    assert result.status == "fired"


def test_a_stale_missed_fire_is_recorded_and_abandoned(database, schedule, trace_id):
    """Catch-up is bounded. A fire from days ago is noted and dropped; the
    alternative is a burst of stale tasks after any long outage."""
    result = fire(
        database, schedule.schedule_id, trace_id, now=NOON + timedelta(days=3), startup=True
    )

    assert result.status == "missed"
    assert result.task_id is None
    assert tasks.list_all(database) == []
    (missed,) = [e for e in events.list_events(database) if e.type == "schedule_missed"]
    assert missed.payload["scheduled_fire_time"] == "2026-03-02T12:00:00Z"


def test_catch_up_bounding_applies_only_at_startup(database, schedule, trace_id):
    """Mid-run, an overdue schedule is still a real fire — the grace window
    bounds *restart* replay, it does not silently drop work."""
    result = fire(
        database, schedule.schedule_id, trace_id, now=NOON + timedelta(days=3), startup=False
    )

    assert result.status == "fired"


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"max_fires_per_day": 0}, "capped"),
        ({"startup": True, "now": NOON + timedelta(days=3)}, "missed"),
    ],
)
def test_every_suppression_still_advances_the_pointer(
    database, schedule, trace_id, kwargs, expected
):
    """A suppressed fire that left ``next_fire_at`` in the past would be
    re-evaluated forever."""
    result = fire(database, schedule.schedule_id, trace_id, **kwargs)

    assert result.status == expected
    assert schedules.get_schedule(database, schedule.schedule_id).next_fire_at > (
        "2026-03-02T12:00:00Z"
    )


def test_a_backwards_clock_jump_does_not_refire_a_completed_slot(database, schedule, trace_id):
    """NTP correction, VM resume, or a manual clock set."""
    first = fire(database, schedule.schedule_id, trace_id)

    with pytest.raises(ValueError, match="not due"):
        fire(database, schedule.schedule_id, trace_id, now=NOON - timedelta(hours=6))

    assert [task.task_id for task in tasks.list_all(database)] == [first.task_id]


def test_a_large_forward_jump_fires_once_not_once_per_missed_slot(database, schedule, trace_id):
    """Twelve missed daily slots must not become twelve tasks."""
    result = fire(database, schedule.schedule_id, trace_id, now=NOON + timedelta(days=12))

    assert result.status == "fired"
    assert len(tasks.list_all(database)) == 1
    assert result.next_fire_at == "2026-03-15T12:00:00Z"


@pytest.mark.parametrize(
    ("cron_expr", "now", "expected"),
    [
        # Spring forward: 02:30 local does not exist on 2026-03-08.
        ("30 2 * * *", "2026-03-08T00:00:00Z", "2026-03-08T02:30:00Z"),
        # Fall back: 01:30 local happens twice. Once in UTC.
        ("30 1 * * *", "2026-11-01T00:00:00Z", "2026-11-01T01:30:00Z"),
    ],
)
def test_daylight_saving_transitions_produce_one_unambiguous_instant(
    database, template, trace_id, cron_expr, now, expected
):
    """Instants are computed in UTC, which is exactly why they stay
    well-defined across the discontinuity."""
    created = schedules.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr=cron_expr,
        enabled=True,
        trace_id=trace_id,
        now=utc(now),
    )

    assert created.next_fire_at == expected
