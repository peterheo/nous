"""Due-schedule scanning and bounded startup catch-up."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

from harness.config import ScheduleSettings
from harness.ids import new_id
from harness.store import schedules as schedule_store
from harness.store.db import Database
from harness.store.schedules import FireResult

InjectionHook = Callable[[sqlite3.Connection], None]


def fire_schedule(
    database: Database,
    schedule_id: str,
    *,
    now: datetime,
    settings: ScheduleSettings,
    budget_defaults: dict[str, int],
    trace_id: str | None = None,
    startup: bool = False,
    after_change: InjectionHook | None = None,
    after_commit: Callable[[], None] | None = None,
) -> FireResult:
    if not settings.enabled:
        raise ValueError("schedules are disabled")
    return schedule_store.process_fire(
        database,
        schedule_id,
        now=now,
        budget_defaults=budget_defaults,
        max_fires_per_day=settings.max_fires_per_day,
        catch_up_grace_s=settings.catch_up_grace_s,
        startup=startup,
        trace_id=trace_id or new_id("trace"),
        after_change=after_change,
        after_commit=after_commit,
    )


def run_due_once(
    database: Database,
    *,
    now: datetime | None,
    settings: ScheduleSettings,
    budget_defaults: dict[str, int],
) -> FireResult | None:
    if not settings.enabled:
        return None
    clock = now or datetime.now(UTC)
    due = schedule_store.due_schedules(database, clock, limit=1)
    if not due:
        return None
    return fire_schedule(
        database,
        due[0].schedule_id,
        now=clock,
        settings=settings,
        budget_defaults=budget_defaults,
    )


def recover_startup(
    database: Database,
    *,
    now: datetime | None,
    settings: ScheduleSettings,
    budget_defaults: dict[str, int],
    after_change: InjectionHook | None = None,
) -> list[FireResult]:
    if not settings.enabled:
        return []
    clock = now or datetime.now(UTC)
    # Snapshot the initially due set: each schedule is considered at most once
    # during startup even when its cadence has many missed occurrences.
    due = schedule_store.due_schedules(database, clock, limit=100_000)
    return [
        fire_schedule(
            database,
            schedule.schedule_id,
            now=clock,
            settings=settings,
            budget_defaults=budget_defaults,
            startup=True,
            after_change=after_change,
        )
        for schedule in due
    ]
