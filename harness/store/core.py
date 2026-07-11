"""Versioned core-memory persistence and review workflow."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass

from harness.ids import utc_now
from harness.store import events
from harness.store.db import Database, transaction


@dataclass(frozen=True, slots=True)
class CoreMemory:
    version: int
    content: str
    diff: str | None
    created_by: str
    pending_review: bool
    created_at: str


def _from_row(row: sqlite3.Row) -> CoreMemory:
    return CoreMemory(
        version=row["version"],
        content=row["content"],
        diff=row["diff"],
        created_by=row["created_by"],
        pending_review=bool(row["pending_review"]),
        created_at=row["created_at"],
    )


def served(database: Database) -> CoreMemory | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM core_memory WHERE pending_review = 0 ORDER BY version DESC LIMIT 1"
        ).fetchone()
    return _from_row(row) if row is not None else None


def pending(database: Database) -> CoreMemory | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM core_memory WHERE pending_review = 1 ORDER BY version DESC LIMIT 1"
        ).fetchone()
    return _from_row(row) if row is not None else None


def write(
    database: Database,
    *,
    content: str,
    diff: str | None,
    created_by: str,
    pending_review: bool,
    trace_id: str,
) -> CoreMemory:
    now = utc_now()
    with transaction(database) as connection:
        version = connection.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM core_memory"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO core_memory(version, content, diff, created_by, pending_review, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (version, content, diff, created_by, int(pending_review), now),
        )
        if not pending_review:
            connection.execute("UPDATE sessions SET core_memory_version = ?", (version,))
        events.append(
            connection,
            trace_id=trace_id,
            event_type="core_memory_written",
            payload={
                "version": version,
                "created_by": created_by,
                "pending_review": pending_review,
            },
        )
    return CoreMemory(version, content, diff, created_by, pending_review, now)


def user_edit(database: Database, content: str, *, trace_id: str) -> CoreMemory:
    return write(
        database,
        content=content,
        diff=None,
        created_by="user",
        pending_review=False,
        trace_id=trace_id,
    )


def approve(database: Database, *, trace_id: str) -> CoreMemory:
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM core_memory WHERE pending_review = 1 ORDER BY version DESC LIMIT 1"
        ).fetchone()
        if row is None:
            raise LookupError("no pending core memory")
        connection.execute(
            "UPDATE core_memory SET pending_review = 0 WHERE version = ?", (row["version"],)
        )
        connection.execute("UPDATE sessions SET core_memory_version = ?", (row["version"],))
        events.append(
            connection,
            trace_id=trace_id,
            event_type="core_memory_approved",
            payload={"version": row["version"]},
        )
        updated = connection.execute(
            "SELECT * FROM core_memory WHERE version = ?", (row["version"],)
        ).fetchone()
    return _from_row(updated)
