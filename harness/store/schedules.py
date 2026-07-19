"""Persistence for operator-ratified task templates and schedules."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from harness.ids import new_id, utc_now
from harness.schedule.cron import CronExpression
from harness.store import events
from harness.store.db import Database, transaction

InjectionHook = Callable[[sqlite3.Connection], None]
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,63}$")


class TemplateNotFound(LookupError):  # noqa: N818
    pass


class ScheduleNotFound(LookupError):  # noqa: N818
    pass


class TemplateHasLiveSchedules(RuntimeError):  # noqa: N818
    pass


@dataclass(frozen=True, slots=True)
class TaskTemplate:
    template_id: str
    name: str
    goal_template: str
    purpose: str
    budget_overrides: dict[str, int] | None
    created_at: str
    disabled_at: str | None


@dataclass(frozen=True, slots=True)
class Schedule:
    schedule_id: str
    template_id: str
    cron_expr: str
    enabled: bool
    overlap_policy: str
    next_fire_at: str
    last_fired_at: str | None
    created_at: str


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _template(row: sqlite3.Row) -> TaskTemplate:
    return TaskTemplate(
        template_id=row["template_id"],
        name=row["name"],
        goal_template=row["goal_template"],
        purpose=row["purpose"],
        budget_overrides=(
            json.loads(row["budget_overrides_json"])
            if row["budget_overrides_json"] is not None
            else None
        ),
        created_at=row["created_at"],
        disabled_at=row["disabled_at"],
    )


def _schedule(row: sqlite3.Row) -> Schedule:
    return Schedule(
        schedule_id=row["schedule_id"],
        template_id=row["template_id"],
        cron_expr=row["cron_expr"],
        enabled=bool(row["enabled"]),
        overlap_policy=row["overlap_policy"],
        next_fire_at=row["next_fire_at"],
        last_fired_at=row["last_fired_at"],
        created_at=row["created_at"],
    )


def _validate_budget_overrides(
    overrides: dict[str, int] | None, defaults: dict[str, int]
) -> dict[str, int] | None:
    if overrides is None:
        return None
    if not isinstance(overrides, dict):
        raise ValueError("budget overrides must be an object")
    normalized: dict[str, int] = {}
    for key, value in overrides.items():
        if key not in defaults:
            raise ValueError(f"unknown budget override: {key}")
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"invalid budget override: {key}")
        if value > defaults[key]:
            raise ValueError(f"budget override exceeds configured default: {key}")
        normalized[key] = value
    return normalized


def create_template(
    database: Database,
    *,
    name: str,
    goal_template: str,
    purpose: str,
    budget_overrides: dict[str, int] | None,
    budget_defaults: dict[str, int],
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> TaskTemplate:
    if not _NAME.fullmatch(name.strip()):
        raise ValueError("invalid template name")
    if not goal_template.strip() or not purpose.strip():
        raise ValueError("template goal and purpose must not be empty")
    validated = _validate_budget_overrides(budget_overrides, budget_defaults)
    template_id = new_id("template")
    now = utc_now()
    with transaction(database) as connection:
        connection.execute(
            "INSERT INTO task_templates(template_id, name, goal_template, purpose, "
            "budget_overrides_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                template_id,
                name.strip(),
                goal_template.strip(),
                purpose.strip(),
                _canonical(validated) if validated is not None else None,
                now,
            ),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="task_template_created",
            payload={"template_id": template_id, "name": name.strip()},
        )
        row = connection.execute(
            "SELECT * FROM task_templates WHERE template_id = ?", (template_id,)
        ).fetchone()
    return _template(row)


def list_templates(database: Database, *, include_disabled: bool = True) -> list[TaskTemplate]:
    where = "" if include_disabled else " WHERE disabled_at IS NULL"
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM task_templates{where} ORDER BY name, template_id"  # noqa: S608
        ).fetchall()
    return [_template(row) for row in rows]


def get_template(database: Database, identifier: str) -> TaskTemplate | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM task_templates WHERE template_id = ? OR name = ?",
            (identifier, identifier),
        ).fetchone()
    return _template(row) if row is not None else None


def remove_template(
    database: Database,
    identifier: str,
    *,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> TaskTemplate:
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM task_templates WHERE template_id = ? OR name = ?",
            (identifier, identifier),
        ).fetchone()
        if row is None:
            raise TemplateNotFound(identifier)
        live = connection.execute(
            "SELECT 1 FROM schedules WHERE template_id = ? AND enabled = 1 LIMIT 1",
            (row["template_id"],),
        ).fetchone()
        if live is not None:
            raise TemplateHasLiveSchedules(identifier)
        connection.execute(
            "UPDATE schedules SET enabled = 0 WHERE template_id = ?", (row["template_id"],)
        )
        connection.execute(
            "UPDATE task_templates SET disabled_at = ? WHERE template_id = ?",
            (now, row["template_id"]),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="task_template_disabled",
            payload={"template_id": row["template_id"], "name": row["name"]},
        )
        updated = connection.execute(
            "SELECT * FROM task_templates WHERE template_id = ?", (row["template_id"],)
        ).fetchone()
    return _template(updated)


def create_schedule(
    database: Database,
    *,
    template_id: str,
    cron_expr: str,
    enabled: bool,
    trace_id: str,
    now: datetime | None = None,
    overlap_policy: str = "skip",
    after_change: InjectionHook | None = None,
) -> Schedule:
    if overlap_policy != "skip":
        raise ValueError("only overlap_policy='skip' is supported")
    parsed = CronExpression.parse(cron_expr)
    clock = now or datetime.now(UTC)
    next_fire_at = parsed.next_fire_at(clock).isoformat().replace("+00:00", "Z")
    schedule_id = new_id("schedule")
    created_at = utc_now()
    with transaction(database) as connection:
        template_row = connection.execute(
            "SELECT * FROM task_templates WHERE template_id = ?", (template_id,)
        ).fetchone()
        if template_row is None:
            raise TemplateNotFound(template_id)
        if template_row["disabled_at"] is not None:
            raise ValueError("template is disabled")
        connection.execute(
            "INSERT INTO schedules(schedule_id, template_id, cron_expr, enabled, "
            "overlap_policy, next_fire_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                schedule_id,
                template_id,
                parsed.source,
                int(enabled),
                overlap_policy,
                next_fire_at,
                created_at,
            ),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="schedule_created",
            payload={
                "schedule_id": schedule_id,
                "template_id": template_id,
                "enabled": enabled,
            },
        )
        row = connection.execute(
            "SELECT * FROM schedules WHERE schedule_id = ?", (schedule_id,)
        ).fetchone()
    return _schedule(row)


def list_schedules(database: Database) -> list[Schedule]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM schedules ORDER BY created_at, schedule_id"
        ).fetchall()
    return [_schedule(row) for row in rows]


def get_schedule(database: Database, identifier: str) -> Schedule | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM schedules WHERE schedule_id = ?", (identifier,)
        ).fetchone()
    return _schedule(row) if row is not None else None


def set_enabled(database: Database, identifier: str, enabled: bool, *, trace_id: str) -> Schedule:
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT s.*, t.disabled_at FROM schedules s JOIN task_templates t "
            "ON t.template_id = s.template_id WHERE s.schedule_id = ?",
            (identifier,),
        ).fetchone()
        if row is None:
            raise ScheduleNotFound(identifier)
        if enabled and row["disabled_at"] is not None:
            raise ValueError("template is disabled")
        connection.execute(
            "UPDATE schedules SET enabled = ? WHERE schedule_id = ?",
            (int(enabled), row["schedule_id"]),
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="schedule_enabled" if enabled else "schedule_disabled",
            payload={"schedule_id": row["schedule_id"], "template_id": row["template_id"]},
        )
        updated = connection.execute(
            "SELECT * FROM schedules WHERE schedule_id = ?", (row["schedule_id"],)
        ).fetchone()
    return _schedule(updated)


def remove_schedule(
    database: Database,
    identifier: str,
    *,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> Schedule:
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM schedules WHERE schedule_id = ?", (identifier,)
        ).fetchone()
        if row is None:
            raise ScheduleNotFound(identifier)
        connection.execute("DELETE FROM schedules WHERE schedule_id = ?", (row["schedule_id"],))
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="schedule_removed",
            payload={"schedule_id": row["schedule_id"], "template_id": row["template_id"]},
        )
    return _schedule(row)


def due_schedules(database: Database, now: datetime, *, limit: int = 1) -> list[Schedule]:
    if now.tzinfo is None:
        raise ValueError("schedule scan timestamp must be timezone-aware")
    timestamp = now.astimezone(UTC).isoformat().replace("+00:00", "Z")
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM schedules WHERE enabled = 1 AND next_fire_at <= ? "
            "ORDER BY next_fire_at, schedule_id LIMIT ?",
            (timestamp, limit),
        ).fetchall()
    return [_schedule(row) for row in rows]


def merged_budgets(template: TaskTemplate, defaults: dict[str, int]) -> dict[str, int]:
    result: dict[str, Any] = dict(defaults)
    result.update(template.budget_overrides or {})
    return result
