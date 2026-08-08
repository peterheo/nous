"""The firing entry points the worker actually calls (invariants 1-2).

Budget note: this module takes `tests/scheduler/` past its ~20 ceiling because
invariant 2, "bounded catch-up", is decided by an argument that only
`harness/schedule/fire.py` supplies. `test_firing.py` proves `process_fire`
handles `startup=True` correctly; nothing proved the one production caller
passes it, so flipping it to `False` left the whole suite green while a long
outage would have replayed every stale slot as a live task.

`jobs/worker.py` reaches schedules only through `run_due_once` and
`recover_startup`. Every test here enters through those, not through the store.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from harness.config import AgentSettings, ScheduleSettings
from harness.schedule import fire
from harness.store import schedules, tasks
from tests.support.clock import utc

DEFAULTS = AgentSettings().budget_snapshot()
NOON = utc("2026-03-02T12:00:00Z")
ENABLED = ScheduleSettings(enabled=True)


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


def test_startup_recovery_abandons_a_stale_slot_instead_of_replaying_it(database, schedule):
    """Invariant 2. A slot older than the grace window is recorded and
    abandoned. This is the assertion that `recover_startup` passes
    `startup=True`: without it the stale slot fires and downtime becomes a
    burst of live tasks."""
    long_after = NOON + timedelta(seconds=ENABLED.catch_up_grace_s + 3600)

    results = fire.recover_startup(
        database, now=long_after, settings=ENABLED, budget_defaults=DEFAULTS
    )

    assert [result.status for result in results] == ["missed"]
    assert results[0].task_id is None
    assert tasks.list_all(database) == []


def test_startup_recovery_considers_a_schedule_once_however_many_slots_it_missed(
    database, schedule
):
    """Invariant 2. The due set is snapshotted before firing, so a cadence with
    many missed occurrences still yields one decision, not one per slot."""
    within_grace = NOON + timedelta(seconds=30)

    results = fire.recover_startup(
        database, now=within_grace, settings=ENABLED, budget_defaults=DEFAULTS
    )

    assert [result.schedule_id for result in results] == [schedule.schedule_id]
    assert len(tasks.list_all(database)) == 1


def test_a_due_schedule_fires_through_the_worker_entry_point(database, schedule):
    """Invariant 1. `run_due_once` is the only path the worker uses; prove the
    scan and the fire are wired to each other."""
    result = fire.run_due_once(database, now=NOON, settings=ENABLED, budget_defaults=DEFAULTS)

    assert result is not None
    assert result.status == "fired"
    assert tasks.get(database, result.task_id).origin == f"schedule:{schedule.schedule_id}"


def test_nothing_due_originates_nothing(database, schedule):
    result = fire.run_due_once(
        database, now=NOON - timedelta(hours=2), settings=ENABLED, budget_defaults=DEFAULTS
    )

    assert result is None
    assert tasks.list_all(database) == []


def test_the_disabled_switch_originates_nothing_on_any_entry_point(database, schedule):
    """The seventh firing outcome in this directory's charter. The switch is
    `[schedules].enabled`, and it defaults to false, so this is the posture a
    fresh deployment runs in."""
    disabled = ScheduleSettings(enabled=False)

    assert (
        fire.run_due_once(database, now=NOON, settings=disabled, budget_defaults=DEFAULTS) is None
    )
    assert (
        fire.recover_startup(database, now=NOON, settings=disabled, budget_defaults=DEFAULTS) == []
    )
    with pytest.raises(ValueError, match="schedules are disabled"):
        fire.fire_schedule(
            database, schedule.schedule_id, now=NOON, settings=disabled, budget_defaults=DEFAULTS
        )

    assert tasks.list_all(database) == []
