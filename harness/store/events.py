"""Append-only event persistence."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from harness.ids import new_id, utc_now
from harness.serialization import canonical_json
from harness.store.db import Database


@dataclass(frozen=True, slots=True)
class Event:
    event_seq: int
    event_id: str
    trace_id: str
    session_id: str | None
    task_id: str | None
    type: str
    payload: dict[str, Any]
    created_at: str


def _from_row(row: sqlite3.Row) -> Event:
    return Event(
        event_seq=row["event_seq"],
        event_id=row["event_id"],
        trace_id=row["trace_id"],
        session_id=row["session_id"],
        task_id=row["task_id"],
        type=row["type"],
        payload=json.loads(row["payload"]),
        created_at=row["created_at"],
    )


def append(
    connection: sqlite3.Connection,
    *,
    trace_id: str,
    event_type: str,
    session_id: str | None = None,
    task_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> Event:
    """Append an immutable event using the caller's active transaction."""
    event_id = new_id("evt")
    created_at = utc_now()
    cursor = connection.execute(
        "INSERT INTO events "
        "(event_id, trace_id, session_id, task_id, type, payload, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            event_id,
            trace_id,
            session_id,
            task_id,
            event_type,
            canonical_json(payload or {}),
            created_at,
        ),
    )
    return Event(
        event_seq=cursor.lastrowid,
        event_id=event_id,
        trace_id=trace_id,
        session_id=session_id,
        task_id=task_id,
        type=event_type,
        payload=payload or {},
        created_at=created_at,
    )


def list_events(database: Database) -> list[Event]:
    """Return events in their authoritative append order."""
    with closing(database.connect()) as connection:
        rows = connection.execute("SELECT * FROM events ORDER BY event_seq").fetchall()
    return [_from_row(row) for row in rows]


def get(database: Database, event_id: str) -> Event:
    """Return one event by its stable provenance ID."""
    with closing(database.connect()) as connection:
        row = connection.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
    if row is None:
        raise LookupError(event_id)
    return _from_row(row)


def list_by_types(database: Database, types: tuple[str, ...], *, limit: int = 200) -> list[Event]:
    """Return the newest events of the given types, oldest first."""
    if not types:
        return []
    placeholders = ",".join("?" for _ in types)
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM events WHERE type IN ({placeholders}) "  # noqa: S608 - placeholders
            "ORDER BY event_seq DESC LIMIT ?",
            (*types, limit),
        ).fetchall()
    return [_from_row(row) for row in reversed(rows)]


def latest_for_task(database: Database, task_id: str, event_type: str) -> Event | None:
    """Return the newest event of one type for a task, if present."""
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM events WHERE task_id = ? AND type = ? ORDER BY event_seq DESC LIMIT 1",
            (task_id, event_type),
        ).fetchone()
    return _from_row(row) if row else None
