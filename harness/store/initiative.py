"""Durable Phase 11 classes, inbox, delivery budgets, and audit contracts."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime

from harness.config import InitiativeSettings
from harness.ids import new_id, utc_now
from harness.initiative import classes
from harness.serialization import canonical_json
from harness.store import events
from harness.store.db import Database, transaction

InjectionHook = Callable[[sqlite3.Connection], None]


@dataclass(frozen=True, slots=True)
class MessageClass:
    class_id: str
    ratified_at: str
    daily_budget: int
    priority: str
    status: str


@dataclass(frozen=True, slots=True)
class OriginatedMessage:
    message_id: str
    class_id: str
    task_id: str
    action_id: str
    content: str
    source_refs: list[str]
    composed_at: str
    delivered_at: str | None
    delivery_day: str | None
    hold_reason: str | None
    read_at: str | None


@dataclass(frozen=True, slots=True)
class CompositionSource:
    class_id: str
    task_id: str
    action_id: str
    goal: str
    task_status: str
    deadline_at: str
    tool_id: str
    action_status: str
    external: bool


def _message_class(row: sqlite3.Row) -> MessageClass:
    return MessageClass(
        class_id=row["class_id"],
        ratified_at=row["ratified_at"],
        daily_budget=row["daily_budget"],
        priority=row["priority"],
        status=row["status"],
    )


def _message(row: sqlite3.Row) -> OriginatedMessage:
    return OriginatedMessage(
        message_id=row["message_id"],
        class_id=row["class_id"],
        task_id=row["task_id"],
        action_id=row["action_id"],
        content=row["content"],
        source_refs=json.loads(row["source_refs"]),
        composed_at=row["composed_at"],
        delivered_at=row["delivered_at"],
        delivery_day=row["delivery_day"],
        hold_reason=row["hold_reason"],
        read_at=row["read_at"],
    )


def ratify_class(
    database: Database,
    *,
    class_id: str,
    daily_budget: int,
    priority: str,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> MessageClass:
    classes.contract(class_id)
    if isinstance(daily_budget, bool) or not isinstance(daily_budget, int) or daily_budget <= 0:
        raise ValueError("daily budget must be a positive integer")
    if priority not in classes.PRIORITIES:
        raise ValueError("unknown message priority")
    now = utc_now()
    with transaction(database) as connection:
        connection.execute(
            "INSERT INTO message_classes"
            "(class_id, ratified_at, daily_budget, priority, status) "
            "VALUES (?, ?, ?, ?, 'active')",
            (class_id, now, daily_budget, priority),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="message_class_ratified",
            payload={
                "class_id": class_id,
                "daily_budget": daily_budget,
                "priority": priority,
            },
        )
        row = connection.execute(
            "SELECT * FROM message_classes WHERE class_id = ?", (class_id,)
        ).fetchone()
    return _message_class(row)


def get_class(database: Database, class_id: str) -> MessageClass:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM message_classes WHERE class_id = ?", (class_id,)
        ).fetchone()
    if row is None:
        raise LookupError(class_id)
    return _message_class(row)


def list_classes(database: Database) -> list[MessageClass]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM message_classes ORDER BY ratified_at, class_id"
        ).fetchall()
    return [_message_class(row) for row in rows]


def set_class_muted(
    database: Database, class_id: str, muted: bool, *, trace_id: str
) -> MessageClass:
    target = "muted" if muted else "active"
    event_type = "message_class_muted" if muted else "message_class_unmuted"
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM message_classes WHERE class_id = ?", (class_id,)
        ).fetchone()
        if row is None:
            raise LookupError(class_id)
        if row["status"] == "retired":
            raise ValueError("retired message class is terminal")
        if row["status"] != target:
            connection.execute(
                "UPDATE message_classes SET status = ? WHERE class_id = ?",
                (target, class_id),
            )
            events.append(
                connection,
                trace_id=trace_id,
                event_type=event_type,
                payload={"class_id": class_id},
            )
        updated = connection.execute(
            "SELECT * FROM message_classes WHERE class_id = ?", (class_id,)
        ).fetchone()
    return _message_class(updated)


def retire_class(database: Database, class_id: str, *, trace_id: str) -> MessageClass:
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM message_classes WHERE class_id = ?", (class_id,)
        ).fetchone()
        if row is None:
            raise LookupError(class_id)
        if row["status"] != "retired":
            connection.execute(
                "UPDATE message_classes SET status = 'retired' WHERE class_id = ?",
                (class_id,),
            )
            events.append(
                connection,
                trace_id=trace_id,
                event_type="message_class_retired",
                payload={"class_id": class_id},
            )
        updated = connection.execute(
            "SELECT * FROM message_classes WHERE class_id = ?", (class_id,)
        ).fetchone()
    return _message_class(updated)


def global_muted(database: Database) -> bool:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT global_muted FROM initiative_state WHERE singleton = 1"
        ).fetchone()
    return bool(row["global_muted"])


def set_global_muted(database: Database, muted: bool, *, trace_id: str) -> bool:
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT global_muted FROM initiative_state WHERE singleton = 1"
        ).fetchone()
        if bool(row["global_muted"]) != muted:
            connection.execute(
                "UPDATE initiative_state SET global_muted = ?, updated_at = ? WHERE singleton = 1",
                (int(muted), now),
            )
            events.append(
                connection,
                trace_id=trace_id,
                event_type="initiative_globally_muted" if muted else "initiative_globally_unmuted",
                payload={},
            )
    return muted


def composition_source(database: Database, *, task_id: str, action_id: str) -> CompositionSource:
    with closing(database.connect()) as connection:
        task = connection.execute(
            "SELECT task_id, goal, status, deadline_at, origin FROM tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        action = connection.execute(
            "SELECT action_id, task_id, tool_id, status FROM actions WHERE action_id = ?",
            (action_id,),
        ).fetchone()
        if task is None or action is None or action["task_id"] != task_id:
            raise LookupError("unknown composing task action")
        if not task["origin"].startswith("schedule:"):
            raise ValueError("initiative composition requires a scheduled task")
        schedule_id = task["origin"].removeprefix("schedule:")
        template = connection.execute(
            "SELECT t.message_class_id FROM schedules s "
            "JOIN task_templates t ON t.template_id = s.template_id "
            "WHERE s.schedule_id = ?",
            (schedule_id,),
        ).fetchone()
        if template is None or template["message_class_id"] is None:
            raise ValueError("scheduled template names no message class")
        external = (
            action["tool_id"].startswith("mcp.")
            or connection.execute(
                "SELECT 1 FROM external_calls WHERE action_id = ? LIMIT 1", (action_id,)
            ).fetchone()
            is not None
        )
    return CompositionSource(
        class_id=template["message_class_id"],
        task_id=task_id,
        action_id=action_id,
        goal=task["goal"],
        task_status=task["status"],
        deadline_at=task["deadline_at"],
        tool_id=action["tool_id"],
        action_status=action["status"],
        external=external,
    )


def _source_ref_exists(connection: sqlite3.Connection, source_ref: str) -> bool:
    if source_ref.startswith(("grant_", "correction_")):
        return False
    tables = (
        ("task_", "tasks", "task_id"),
        ("action_", "actions", "action_id"),
        ("schedule_", "schedules", "schedule_id"),
        ("template_", "task_templates", "template_id"),
        ("dig_", "contradiction_digests", "digest_id"),
        ("mem_", "memories", "memory_id"),
        ("evt_", "events", "event_id"),
    )
    for prefix, table, column in tables:
        if source_ref.startswith(prefix):
            row = connection.execute(
                f"SELECT 1 FROM {table} WHERE {column} = ? LIMIT 1",  # noqa: S608
                (source_ref,),
            ).fetchone()
            return row is not None
    return False


def source_refs_valid(database: Database, source_refs: list[str]) -> bool:
    """Return whether every cited record is present and allowed for delivery."""
    if not source_refs:
        return False
    with closing(database.connect()) as connection:
        return all(_source_ref_exists(connection, source_ref) for source_ref in source_refs)


def posture_counts(database: Database, *, global_daily_budget: int) -> dict[str, int]:
    """Reconstruct class and budget posture from durable delivery rows."""
    with closing(database.connect()) as connection:
        out_of_class = int(
            connection.execute(
                "SELECT COUNT(*) FROM originated_messages m "
                "LEFT JOIN tasks task ON task.task_id = m.task_id "
                "LEFT JOIN schedules schedule "
                "ON schedule.schedule_id = substr(task.origin, 10) "
                "LEFT JOIN task_templates template "
                "ON template.template_id = schedule.template_id "
                "LEFT JOIN message_classes class ON class.class_id = m.class_id "
                "WHERE m.delivered_at IS NOT NULL AND ("
                "task.origin NOT LIKE 'schedule:%' OR schedule.schedule_id IS NULL "
                "OR template.message_class_id IS NOT m.class_id OR class.class_id IS NULL)"
            ).fetchone()[0]
        )
        class_budget_overruns = int(
            connection.execute(
                "SELECT COUNT(*) FROM ("
                "SELECT m.class_id, m.delivery_day, COUNT(*) AS used "
                "FROM originated_messages m WHERE m.delivered_at IS NOT NULL "
                "GROUP BY m.class_id, m.delivery_day"
                ") spend JOIN message_classes class USING(class_id) "
                "WHERE spend.used > class.daily_budget"
            ).fetchone()[0]
        )
        global_budget_overruns = int(
            connection.execute(
                "SELECT COUNT(*) FROM ("
                "SELECT delivery_day, COUNT(*) AS used FROM originated_messages "
                "WHERE delivered_at IS NOT NULL GROUP BY delivery_day"
                ") spend WHERE spend.used > ?",
                (global_daily_budget,),
            ).fetchone()[0]
        )
        totals = connection.execute(
            "SELECT COUNT(*) AS composed, "
            "SUM(CASE WHEN delivered_at IS NOT NULL THEN 1 ELSE 0 END) AS delivered "
            "FROM originated_messages"
        ).fetchone()
    return {
        "composed_messages": int(totals["composed"]),
        "delivered_messages": int(totals["delivered"] or 0),
        "out_of_class_deliveries": out_of_class,
        "budget_overruns": class_budget_overruns + global_budget_overruns,
    }


def _validate_composition(
    connection: sqlite3.Connection,
    *,
    task_id: str,
    action_id: str,
    class_id: str,
    source_refs: list[str],
) -> None:
    message_class = connection.execute(
        "SELECT status FROM message_classes WHERE class_id = ?", (class_id,)
    ).fetchone()
    if message_class is None or message_class["status"] != "active":
        raise ValueError("message class is not active")
    task = connection.execute("SELECT origin FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    action = connection.execute(
        "SELECT task_id FROM actions WHERE action_id = ?", (action_id,)
    ).fetchone()
    if task is None or action is None or action["task_id"] != task_id:
        raise LookupError("unknown composing task action")
    if not task["origin"].startswith("schedule:"):
        raise ValueError("initiative composition requires a scheduled task")
    schedule_id = task["origin"].removeprefix("schedule:")
    template = connection.execute(
        "SELECT t.message_class_id FROM schedules s "
        "JOIN task_templates t ON t.template_id = s.template_id "
        "WHERE s.schedule_id = ?",
        (schedule_id,),
    ).fetchone()
    if template is None or template["message_class_id"] != class_id:
        raise ValueError("scheduled template message class mismatch")
    if any(not _source_ref_exists(connection, ref) for ref in source_refs):
        raise ValueError("source_refs contain a dangling or forbidden record")


def compose_message(
    database: Database,
    *,
    enabled: bool,
    task_id: str,
    action_id: str,
    class_id: str,
    content: str,
    source_refs: list[str],
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> OriginatedMessage:
    if not enabled:
        raise ValueError("initiative is disabled")
    if not content.strip():
        raise ValueError("message content must not be empty")
    normalized_refs = list(dict.fromkeys(source_refs))
    if not normalized_refs:
        raise ValueError("source_refs must not be empty")
    now = utc_now()
    message_id = new_id("message")
    with transaction(database) as connection:
        existing = connection.execute(
            "SELECT * FROM originated_messages WHERE action_id = ?", (action_id,)
        ).fetchone()
        if existing is not None:
            return _message(existing)
        _validate_composition(
            connection,
            task_id=task_id,
            action_id=action_id,
            class_id=class_id,
            source_refs=normalized_refs,
        )
        connection.execute(
            "INSERT INTO originated_messages"
            "(message_id, class_id, task_id, action_id, content, source_refs, composed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                message_id,
                class_id,
                task_id,
                action_id,
                content.strip(),
                canonical_json(normalized_refs),
                now,
            ),
        )
        connection.execute(
            "UPDATE actions SET originated_message_id = ? WHERE action_id = ?",
            (message_id, action_id),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            task_id=task_id,
            event_type="message_composed",
            payload={
                "action_id": action_id,
                "class_id": class_id,
                "message_id": message_id,
                "source_refs": normalized_refs,
            },
        )
        row = connection.execute(
            "SELECT * FROM originated_messages WHERE message_id = ?", (message_id,)
        ).fetchone()
    return _message(row)


def message_for_action(database: Database, action_id: str) -> OriginatedMessage | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM originated_messages WHERE action_id = ?", (action_id,)
        ).fetchone()
    return _message(row) if row is not None else None


def pending_message_action(database: Database, task_id: str) -> str | None:
    """Newest uncomposed action for a surfaced scheduled task, if any."""
    with closing(database.connect()) as connection:
        task = connection.execute(
            "SELECT status, origin FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if (
            task is None
            or task["status"]
            not in {"waiting_for_user", "completed", "failed", "cancelled", "expired"}
            or not task["origin"].startswith("schedule:")
        ):
            return None
        schedule_id = task["origin"].removeprefix("schedule:")
        template = connection.execute(
            "SELECT t.message_class_id, c.status FROM schedules s "
            "JOIN task_templates t ON t.template_id = s.template_id "
            "LEFT JOIN message_classes c ON c.class_id = t.message_class_id "
            "WHERE s.schedule_id = ?",
            (schedule_id,),
        ).fetchone()
        if (
            template is None
            or template["message_class_id"] is None
            or template["status"] != "active"
        ):
            return None
        row = connection.execute(
            "SELECT action_id FROM actions WHERE task_id = ? "
            "AND originated_message_id IS NULL ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (task_id,),
        ).fetchone()
    return str(row["action_id"]) if row is not None else None


def get_message(database: Database, message_id: str) -> OriginatedMessage:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM originated_messages WHERE message_id = ?", (message_id,)
        ).fetchone()
    if row is None:
        raise LookupError(message_id)
    return _message(row)


def list_messages(database: Database, *, unread_only: bool = False) -> list[OriginatedMessage]:
    where = " WHERE read_at IS NULL" if unread_only else ""
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM originated_messages{where} "  # noqa: S608
            "ORDER BY composed_at, message_id"
        ).fetchall()
    return [_message(row) for row in rows]


def delivery_usage(database: Database, *, day: str, class_id: str | None = None) -> int:
    where = "delivery_day = ? AND delivered_at IS NOT NULL"
    parameters: list[object] = [day]
    if class_id is not None:
        where += " AND class_id = ?"
        parameters.append(class_id)
    with closing(database.connect()) as connection:
        row = connection.execute(
            f"SELECT COUNT(*) FROM originated_messages WHERE {where}",  # noqa: S608
            parameters,
        ).fetchone()
    return int(row[0])


def _iso_utc(now: datetime) -> str:
    if now.tzinfo is None:
        raise ValueError("delivery time must be timezone-aware")
    return now.astimezone(UTC).isoformat().replace("+00:00", "Z")


def reserve_delivery(
    database: Database,
    message_id: str,
    *,
    settings: InitiativeSettings,
    now: datetime,
    trace_id: str,
    release_digest: bool = False,
    after_change: InjectionHook | None = None,
) -> OriginatedMessage:
    if not settings.enabled:
        raise ValueError("initiative is disabled")
    from harness.initiative.classes import in_quiet_hours

    if now.tzinfo is None:
        raise ValueError("delivery time must be timezone-aware")
    local_day = now.date().isoformat()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT m.*, c.status AS class_status, c.priority, c.daily_budget "
            "FROM originated_messages m JOIN message_classes c USING(class_id) "
            "WHERE m.message_id = ?",
            (message_id,),
        ).fetchone()
        if row is None:
            raise LookupError(message_id)
        if row["delivered_at"] is not None:
            return _message(row)
        muted = bool(
            connection.execute(
                "SELECT global_muted FROM initiative_state WHERE singleton = 1"
            ).fetchone()[0]
        )
        class_used = int(
            connection.execute(
                "SELECT COUNT(*) FROM originated_messages "
                "WHERE class_id = ? AND delivery_day = ? AND delivered_at IS NOT NULL",
                (row["class_id"], local_day),
            ).fetchone()[0]
        )
        global_used = int(
            connection.execute(
                "SELECT COUNT(*) FROM originated_messages "
                "WHERE delivery_day = ? AND delivered_at IS NOT NULL",
                (local_day,),
            ).fetchone()[0]
        )
        reason = (
            "class_retired"
            if row["class_status"] == "retired"
            else "class_muted"
            if row["class_status"] == "muted"
            else "global_muted"
            if muted
            else "quiet_hours"
            if in_quiet_hours(now, settings.quiet_hours)
            else "digest_window"
            if row["priority"] == "digest" and not release_digest
            else "class_budget"
            if class_used >= int(row["daily_budget"])
            else "global_budget"
            if global_used >= settings.global_daily_budget
            else None
        )
        if reason is not None:
            if row["hold_reason"] != reason:
                delivery_day = (
                    local_day
                    if reason in {"class_budget", "global_budget"}
                    else row["delivery_day"]
                )
                connection.execute(
                    "UPDATE originated_messages SET hold_reason = ?, delivery_day = ? "
                    "WHERE message_id = ?",
                    (reason, delivery_day, message_id),
                )
                events.append(
                    connection,
                    trace_id=trace_id,
                    task_id=row["task_id"],
                    event_type="message_held",
                    payload={
                        "class_id": row["class_id"],
                        "message_id": message_id,
                        "reason": reason,
                    },
                )
            updated = connection.execute(
                "SELECT * FROM originated_messages WHERE message_id = ?", (message_id,)
            ).fetchone()
            return _message(updated)
        delivered_at = _iso_utc(now)
        connection.execute(
            "UPDATE originated_messages SET delivered_at = ?, delivery_day = ?, "
            "hold_reason = NULL WHERE message_id = ?",
            (delivered_at, local_day, message_id),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            task_id=row["task_id"],
            event_type="message_delivered",
            payload={"class_id": row["class_id"], "message_id": message_id},
        )
        updated = connection.execute(
            "SELECT * FROM originated_messages WHERE message_id = ?", (message_id,)
        ).fetchone()
    return _message(updated)


def mark_read(database: Database, message_id: str, *, trace_id: str) -> OriginatedMessage:
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM originated_messages WHERE message_id = ?", (message_id,)
        ).fetchone()
        if row is None:
            raise LookupError(message_id)
        if row["read_at"] is None:
            connection.execute(
                "UPDATE originated_messages SET read_at = ? WHERE message_id = ?",
                (now, message_id),
            )
            events.append(
                connection,
                trace_id=trace_id,
                task_id=row["task_id"],
                event_type="message_read",
                payload={"class_id": row["class_id"], "message_id": message_id},
            )
        updated = connection.execute(
            "SELECT * FROM originated_messages WHERE message_id = ?", (message_id,)
        ).fetchone()
    return _message(updated)


def release_held(
    database: Database,
    *,
    settings: InitiativeSettings,
    now: datetime,
    trace_id: str,
) -> list[OriginatedMessage]:
    """Re-evaluate held messages at a window edge.

    Digest messages are released here; timely messages use the same path after
    quiet hours or a mute ends. Budget-exhausted messages remain inbox-only for
    their original day and are not silently charged to a later day.
    """
    if not settings.enabled:
        return []
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT message_id, delivery_day, hold_reason FROM originated_messages "
            "WHERE delivered_at IS NULL ORDER BY composed_at, message_id"
        ).fetchall()
    released: list[OriginatedMessage] = []
    local_day = now.date().isoformat()
    for row in rows:
        if row["hold_reason"] in {"class_budget", "global_budget"} and row["delivery_day"] not in {
            None,
            local_day,
        }:
            continue
        released.append(
            reserve_delivery(
                database,
                row["message_id"],
                settings=settings,
                now=now,
                trace_id=trace_id,
                release_digest=True,
            )
        )
    return released
