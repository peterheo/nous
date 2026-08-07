"""Persistence for operator-ratified task templates and schedules."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from harness.ids import new_id, utc_now
from harness.schedule.cron import CronExpression
from harness.serialization import canonical_json as _canonical
from harness.store import events
from harness.store import jobs as job_store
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
    message_class_id: str | None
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


@dataclass(frozen=True, slots=True)
class FireResult:
    status: str
    schedule_id: str
    scheduled_fire_time: str
    task_id: str | None
    next_fire_at: str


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
        message_class_id=row["message_class_id"],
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
    message_class_id: str | None = None,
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
        if message_class_id is not None:
            message_class = connection.execute(
                "SELECT status FROM message_classes WHERE class_id = ?",
                (message_class_id,),
            ).fetchone()
            if message_class is None or message_class["status"] != "active":
                raise ValueError("message class is not active")
        connection.execute(
            "INSERT INTO task_templates(template_id, name, goal_template, purpose, "
            "budget_overrides_json, message_class_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                template_id,
                name.strip(),
                goal_template.strip(),
                purpose.strip(),
                _canonical(validated) if validated is not None else None,
                message_class_id,
                now,
            ),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="task_template_created",
            payload={
                "template_id": template_id,
                "name": name.strip(),
                "message_class_id": message_class_id,
            },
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


def _text(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("schedule timestamps must be timezone-aware")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _next_future(cron_expr: str, now: datetime) -> str:
    return _text(CronExpression.parse(cron_expr).next_fire_at(now))


def _event_and_advance(
    connection: sqlite3.Connection,
    *,
    row: sqlite3.Row,
    event_type: str,
    trace_id: str,
    scheduled_fire_time: str,
    next_fire_at: str,
) -> FireResult:
    connection.execute(
        "UPDATE schedules SET next_fire_at = ? WHERE schedule_id = ?",
        (next_fire_at, row["schedule_id"]),
    )
    events.append(
        connection,
        trace_id=trace_id,
        event_type=event_type,
        payload={
            "schedule_id": row["schedule_id"],
            "template_id": row["template_id"],
            "scheduled_fire_time": scheduled_fire_time,
            "next_fire_at": next_fire_at,
        },
    )
    status = {
        "schedule_missed": "missed",
        "schedule_skipped_overlap": "overlap",
        "schedule_capped": "capped",
    }[event_type]
    return FireResult(status, row["schedule_id"], scheduled_fire_time, None, next_fire_at)


def process_fire(
    database: Database,
    identifier: str,
    *,
    now: datetime,
    budget_defaults: dict[str, int],
    max_fires_per_day: int,
    catch_up_grace_s: int,
    startup: bool,
    trace_id: str,
    after_change: InjectionHook | None = None,
    after_commit: Callable[[], None] | None = None,
) -> FireResult:
    """Atomically originate or suppress one scheduled fire."""
    now_text = _text(now)
    committed: FireResult | None = None
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT s.*, t.name AS template_name, t.goal_template, t.purpose, "
            "t.budget_overrides_json, t.disabled_at FROM schedules s "
            "JOIN task_templates t ON t.template_id = s.template_id "
            "WHERE s.schedule_id = ?",
            (identifier,),
        ).fetchone()
        if row is None:
            raise ScheduleNotFound(identifier)
        if not row["enabled"] or row["disabled_at"] is not None:
            raise ValueError("schedule is not enabled")
        scheduled_fire_time = row["next_fire_at"]
        scheduled = datetime.fromisoformat(scheduled_fire_time.replace("Z", "+00:00"))
        if scheduled > now.astimezone(UTC):
            raise ValueError("schedule is not due")
        next_fire_at = _next_future(row["cron_expr"], now)

        existing = connection.execute(
            "SELECT task_id FROM events WHERE type = 'schedule_fired' "
            "AND json_extract(payload, '$.schedule_id') = ? "
            "AND json_extract(payload, '$.scheduled_fire_time') = ? LIMIT 1",
            (row["schedule_id"], scheduled_fire_time),
        ).fetchone()
        if existing is not None:
            committed = FireResult(
                "duplicate",
                row["schedule_id"],
                scheduled_fire_time,
                existing["task_id"],
                row["next_fire_at"],
            )
        elif startup and (now.astimezone(UTC) - scheduled).total_seconds() > catch_up_grace_s:
            committed = _event_and_advance(
                connection,
                row=row,
                event_type="schedule_missed",
                trace_id=trace_id,
                scheduled_fire_time=scheduled_fire_time,
                next_fire_at=next_fire_at,
            )
        else:
            origin = f"schedule:{row['schedule_id']}"
            active = connection.execute(
                "SELECT 1 FROM tasks WHERE origin = ? AND status NOT IN "
                "('completed','failed','cancelled','expired') LIMIT 1",
                (origin,),
            ).fetchone()
            if active is not None:
                committed = _event_and_advance(
                    connection,
                    row=row,
                    event_type="schedule_skipped_overlap",
                    trace_id=trace_id,
                    scheduled_fire_time=scheduled_fire_time,
                    next_fire_at=next_fire_at,
                )
            else:
                day_start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
                day_end = day_start + timedelta(days=1)
                fire_count = connection.execute(
                    "SELECT COUNT(*) FROM events WHERE type = 'schedule_fired' "
                    "AND created_at >= ? AND created_at < ?",
                    (_text(day_start), _text(day_end)),
                ).fetchone()[0]
                if fire_count >= max_fires_per_day:
                    committed = _event_and_advance(
                        connection,
                        row=row,
                        event_type="schedule_capped",
                        trace_id=trace_id,
                        scheduled_fire_time=scheduled_fire_time,
                        next_fire_at=next_fire_at,
                    )
                else:
                    task_id = new_id("task")
                    budget_overrides = (
                        json.loads(row["budget_overrides_json"])
                        if row["budget_overrides_json"] is not None
                        else {}
                    )
                    budgets = dict(budget_defaults)
                    budgets.update(budget_overrides)
                    deadline = _text(
                        now.astimezone(UTC) + timedelta(seconds=int(budgets["task_deadline_s"]))
                    )
                    spent = {
                        "steps": 0,
                        "tool_calls": 0,
                        "failures": 0,
                        "consecutive_failures": 0,
                        "revisions": 0,
                    }
                    from harness.schedule.cron import expand_placeholders

                    goal = expand_placeholders(row["goal_template"], scheduled)
                    connection.execute(
                        "INSERT INTO tasks(task_id, goal, status, budgets, spent, deadline_at, "
                        "created_at, updated_at, origin) "
                        "VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?)",
                        (
                            task_id,
                            goal,
                            _canonical(budgets),
                            _canonical(spent),
                            deadline,
                            now_text,
                            now_text,
                            origin,
                        ),
                    )
                    events.append(
                        connection,
                        trace_id=trace_id,
                        task_id=task_id,
                        event_type="task_created",
                        payload={"deadline_at": deadline, "origin": origin},
                    )
                    job_store.enqueue_in_transaction(
                        connection,
                        kind="agent_step",
                        payload={"task_id": task_id, "trace_id": trace_id},
                        priority=1,
                    )
                    connection.execute(
                        "UPDATE schedules SET last_fired_at = ?, next_fire_at = ? "
                        "WHERE schedule_id = ?",
                        (scheduled_fire_time, next_fire_at, row["schedule_id"]),
                    )
                    events.append(
                        connection,
                        trace_id=trace_id,
                        task_id=task_id,
                        event_type="schedule_fired",
                        payload={
                            "schedule_id": row["schedule_id"],
                            "template_id": row["template_id"],
                            "template_name": row["template_name"],
                            "scheduled_fire_time": scheduled_fire_time,
                            "next_fire_at": next_fire_at,
                        },
                    )
                    committed = FireResult(
                        "fired",
                        row["schedule_id"],
                        scheduled_fire_time,
                        task_id,
                        next_fire_at,
                    )
        if after_change is not None:
            after_change(connection)
    if after_commit is not None:
        after_commit()
    if committed is None:
        raise RuntimeError("schedule fire produced no outcome")
    return committed


def surface_task_status(database: Database, task_id: str, *, trace_id: str) -> bool:
    """Append one metadata-only relay notice for a parked or terminal scheduled task."""
    with transaction(database) as connection:
        task = connection.execute(
            "SELECT task_id, status, version, origin FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if task is None or not task["origin"].startswith("schedule:"):
            return False
        if task["status"] == "waiting_for_user":
            suffix = "awaiting input"
        elif task["status"] in {"completed", "failed", "cancelled", "expired"}:
            suffix = "finished"
        else:
            return False
        existing = connection.execute(
            "SELECT 1 FROM events WHERE task_id = ? AND type = 'scheduled_task_notice' "
            "AND json_extract(payload, '$.task_version') = ? LIMIT 1",
            (task_id, task["version"]),
        ).fetchone()
        if existing is not None:
            return False
        fired = connection.execute(
            "SELECT payload FROM events WHERE task_id = ? AND type = 'schedule_fired' "
            "ORDER BY event_seq LIMIT 1",
            (task_id,),
        ).fetchone()
        if fired is None:
            return False
        task_name = str(json.loads(fired["payload"]).get("template_name") or "scheduled task")
        schedule_id = task["origin"].removeprefix("schedule:")
        ingest_review_count = int(
            connection.execute(
                "SELECT COUNT(*) FROM memory_review r "
                "JOIN memories m ON m.memory_id = r.memory_id "
                "JOIN ingest_items i ON i.item_id = m.ingest_item_id "
                "JOIN ingest_sources s ON s.source_id = i.source_id "
                "WHERE s.schedule_id = ? AND r.resolved_at IS NULL",
                (schedule_id,),
            ).fetchone()[0]
        )
        message = f"task {task_name} {suffix}"
        if ingest_review_count:
            message += f"; {ingest_review_count} ingestion reviews pending"
        # The payload is an intentionally closed metadata shape. Task result,
        # goal, tool arguments, and action receipts never enter the relay event.
        payload = {
            "message": message,
            "status": task["status"],
            "task_name": task_name,
            "task_version": task["version"],
        }
        if ingest_review_count:
            payload["ingest_review_count"] = ingest_review_count
        events.append(
            connection,
            trace_id=trace_id,
            task_id=task_id,
            event_type="scheduled_task_notice",
            payload=payload,
        )
    return True
