"""Versioned core-memory persistence and review workflow."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass

from harness.ids import utc_now
from harness.store import events
from harness.store.db import Database, transaction

_SCRUB_TOKEN = re.compile(r"[A-Za-z0-9]{3,}")
# Generic words that would over-scrub unrelated digest lines.
_SCRUB_STOPWORDS = {
    "and",
    "are",
    "for",
    "from",
    "has",
    "have",
    "not",
    "the",
    "that",
    "this",
    "user",
    "was",
    "with",
    "your",
}


PARTITIONS = ("personal", "work")


@dataclass(frozen=True, slots=True)
class CoreMemory:
    version: int
    content: str
    diff: str | None
    created_by: str
    pending_review: bool
    created_at: str
    partition: str = "personal"


def _from_row(row: sqlite3.Row) -> CoreMemory:
    return CoreMemory(
        version=row["version"],
        content=row["content"],
        diff=row["diff"],
        created_by=row["created_by"],
        pending_review=bool(row["pending_review"]),
        created_at=row["created_at"],
        partition=row["partition"],
    )


def served(database: Database, *, partition: str = "personal") -> CoreMemory | None:
    """The served block for one partition (BUILD_SPEC_PHASE8 §6.4).

    Core blocks are partitioned exactly like the memories they summarize. With
    every shipped row at the default partition this is the pre-Phase-8 query.
    """
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM core_memory WHERE pending_review = 0 AND partition = ? "
            "ORDER BY version DESC LIMIT 1",
            (partition,),
        ).fetchone()
    return _from_row(row) if row is not None else None


# A pending candidate is meaningful only while it is newer than what is
# served; a later auto-apply or user edit makes an older candidate stale.
_PENDING_SQL = (
    "SELECT * FROM core_memory WHERE pending_review = 1 AND partition = :partition "
    "AND version > (SELECT COALESCE(MAX(version), 0) FROM core_memory "
    "WHERE pending_review = 0 AND partition = :partition) "
    "ORDER BY version DESC LIMIT 1"
)


def pending(database: Database, *, partition: str = "personal") -> CoreMemory | None:
    with closing(database.connect()) as connection:
        row = connection.execute(_PENDING_SQL, {"partition": partition}).fetchone()
    return _from_row(row) if row is not None else None


def scrub_for_deletion_in_transaction(
    connection: sqlite3.Connection,
    *,
    deleted_value: str,
    subject_key: str,
    trace_id: str,
    partition: str = "personal",
) -> int | None:
    """Drop served-digest lines derived from a deleted memory, model-free.

    Part of the §5.1 deletion contract: runs inside the deletion
    transaction. Over-removal is acceptable by design; the queued rebuild
    restores anything scrubbed too eagerly. Event payloads carry counts
    only — never the removed content. Only the deleted memory's own
    partition can contain lines derived from it, so only that block is
    scrubbed.
    """
    row = connection.execute(
        "SELECT * FROM core_memory WHERE pending_review = 0 AND partition = ? "
        "ORDER BY version DESC LIMIT 1",
        (partition,),
    ).fetchone()
    if row is None:
        return None
    tokens = {
        token.lower()
        for token in _SCRUB_TOKEN.findall(f"{deleted_value} {subject_key}")
        if token.lower() not in _SCRUB_STOPWORDS
    }
    if not tokens:
        return None
    patterns = [re.compile(rf"\b{re.escape(token)}\b", re.IGNORECASE) for token in tokens]
    lines = row["content"].splitlines()
    kept = [line for line in lines if not any(pattern.search(line) for pattern in patterns)]
    if len(kept) == len(lines):
        return None
    version = connection.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 FROM core_memory"
    ).fetchone()[0]
    connection.execute(
        "INSERT INTO core_memory(version, content, diff, created_by, pending_review, created_at, "
        "partition) VALUES (?, ?, NULL, 'consolidation', 0, ?, ?)",
        (version, "\n".join(kept), utc_now(), partition),
    )
    connection.execute(
        "UPDATE sessions SET core_memory_version = ? WHERE partition = ?", (version, partition)
    )
    events.append(
        connection,
        trace_id=trace_id,
        event_type="core_memory_scrubbed",
        payload={"removed_lines": len(lines) - len(kept), "version": version},
    )
    return version


def write(
    database: Database,
    *,
    content: str,
    diff: str | None,
    created_by: str,
    pending_review: bool,
    trace_id: str,
    partition: str = "personal",
) -> CoreMemory:
    if partition not in PARTITIONS:
        raise ValueError(f"unknown partition: {partition}")
    now = utc_now()
    with transaction(database) as connection:
        # Versions stay globally monotonic; serving is scoped per partition.
        version = connection.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM core_memory"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO core_memory(version, content, diff, created_by, pending_review, "
            "created_at, partition) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (version, content, diff, created_by, int(pending_review), now, partition),
        )
        if not pending_review:
            connection.execute(
                "UPDATE sessions SET core_memory_version = ? WHERE partition = ?",
                (version, partition),
            )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="core_memory_written",
            payload={
                "version": version,
                "created_by": created_by,
                "pending_review": pending_review,
                "partition": partition,
            },
        )
    return CoreMemory(version, content, diff, created_by, pending_review, now, partition)


def user_edit(
    database: Database, content: str, *, trace_id: str, partition: str = "personal"
) -> CoreMemory:
    return write(
        database,
        content=content,
        diff=None,
        created_by="user",
        pending_review=False,
        trace_id=trace_id,
        partition=partition,
    )


def approve(database: Database, *, trace_id: str, partition: str = "personal") -> CoreMemory:
    with transaction(database) as connection:
        row = connection.execute(_PENDING_SQL, {"partition": partition}).fetchone()
        if row is None:
            raise LookupError("no pending core memory")
        connection.execute(
            "UPDATE core_memory SET pending_review = 0 WHERE version = ?", (row["version"],)
        )
        connection.execute(
            "UPDATE sessions SET core_memory_version = ? WHERE partition = ?",
            (row["version"], partition),
        )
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
