"""Contradiction digest persistence and operator-only resolution (Phase 8 §6.3)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass

from harness.ids import new_id, utc_now
from harness.store import events, memories
from harness.store.db import Database, transaction

RESOLUTIONS = ("superseded_a", "superseded_b", "kept_both")


@dataclass(frozen=True, slots=True)
class Digest:
    digest_id: str
    created_at: str
    status: str
    reviewed_at: str | None


@dataclass(frozen=True, slots=True)
class DigestItem:
    digest_id: str
    memory_id_a: str
    memory_id_b: str
    detected_at: str
    resolution: str | None
    suggested_resolution: str | None


def _digest(row: sqlite3.Row) -> Digest:
    return Digest(
        digest_id=row["digest_id"],
        created_at=row["created_at"],
        status=row["status"],
        reviewed_at=row["reviewed_at"],
    )


def _item(row: sqlite3.Row) -> DigestItem:
    return DigestItem(
        digest_id=row["digest_id"],
        memory_id_a=row["memory_id_a"],
        memory_id_b=row["memory_id_b"],
        detected_at=row["detected_at"],
        resolution=row["resolution"],
        suggested_resolution=row["suggested_resolution"],
    )


def pair_candidates(
    database: Database, *, limit: int
) -> list[tuple[memories.Memory, memories.Memory]]:
    """Deterministic candidate pairs: parallel current rows on one subject.

    This is exactly the shape the supersession machinery leaves behind when
    it declines to supersede (the Phase 7 contained-contradiction rows). The
    model never free-scans the store; pairs already recorded in any digest
    are excluded in either order.
    """
    if limit <= 0:
        return []
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT a.memory_id AS id_a, b.memory_id AS id_b FROM memories a "
            "JOIN memories b ON b.subject_key = a.subject_key AND b.memory_id != a.memory_id "
            "WHERE a.valid_until IS NULL AND a.tombstoned = 0 "
            "AND b.valid_until IS NULL AND b.tombstoned = 0 "
            "AND a.value != b.value "
            "AND (a.created_at < b.created_at "
            "OR (a.created_at = b.created_at AND a.memory_id < b.memory_id)) "
            "ORDER BY a.created_at, a.memory_id LIMIT ?",
            (limit,),
        ).fetchall()
    pairs: list[tuple[memories.Memory, memories.Memory]] = []
    for row in rows:
        if _pair_recorded(database, row["id_a"], row["id_b"]):
            continue
        pairs.append((memories.get(database, row["id_a"]), memories.get(database, row["id_b"])))
    return pairs


def _pair_recorded(database: Database, memory_id_a: str, memory_id_b: str) -> bool:
    with closing(database.connect()) as connection:
        return (
            connection.execute(
                "SELECT 1 FROM contradiction_items WHERE "
                "(memory_id_a = :a AND memory_id_b = :b) OR "
                "(memory_id_a = :b AND memory_id_b = :a)",
                {"a": memory_id_a, "b": memory_id_b},
            ).fetchone()
            is not None
        )


def record_pair(
    database: Database,
    *,
    memory_id_a: str,
    memory_id_b: str,
    max_items: int,
    trace_id: str,
) -> str | None:
    """Record one confirmed pair into the open digest, respecting the cap.

    Returns the digest id, or ``None`` when the open digest is full — the
    pair stays undigested and is re-detected on a later pass.
    """
    now = utc_now()
    with transaction(database) as connection:
        open_row = connection.execute(
            "SELECT * FROM contradiction_digests WHERE status = 'open' ORDER BY created_at LIMIT 1"
        ).fetchone()
        if open_row is None:
            digest_id = new_id("dig")
            connection.execute(
                "INSERT INTO contradiction_digests (digest_id, created_at, status) "
                "VALUES (?, ?, 'open')",
                (digest_id, now),
            )
            events.append(
                connection,
                trace_id=trace_id,
                event_type="contradiction_digest_opened",
                payload={"digest_id": digest_id},
            )
        else:
            digest_id = open_row["digest_id"]
        count = connection.execute(
            "SELECT COUNT(*) FROM contradiction_items WHERE digest_id = ?", (digest_id,)
        ).fetchone()[0]
        if count >= max_items:
            return None
        connection.execute(
            "INSERT INTO contradiction_items "
            "(digest_id, memory_id_a, memory_id_b, detected_at) VALUES (?, ?, ?, ?)",
            (digest_id, memory_id_a, memory_id_b, now),
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="contradiction_detected",
            payload={
                "digest_id": digest_id,
                "memory_id_a": memory_id_a,
                "memory_id_b": memory_id_b,
            },
        )
    return digest_id


def list_digests(database: Database, *, status: str | None = None) -> list[Digest]:
    with closing(database.connect()) as connection:
        if status is None:
            rows = connection.execute(
                "SELECT * FROM contradiction_digests ORDER BY created_at, digest_id"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM contradiction_digests WHERE status = ? "
                "ORDER BY created_at, digest_id",
                (status,),
            ).fetchall()
    return [_digest(row) for row in rows]


def list_items(database: Database, digest_id: str) -> list[DigestItem]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM contradiction_items WHERE digest_id = ? "
            "ORDER BY detected_at, memory_id_a",
            (digest_id,),
        ).fetchall()
    return [_item(row) for row in rows]


def set_suggestion(
    database: Database,
    digest_id: str,
    *,
    memory_id_a: str,
    memory_id_b: str,
    suggestion: str,
) -> None:
    """Store an inert suggestion. Nothing in the harness acts on this value."""
    if suggestion not in RESOLUTIONS:
        raise ValueError(f"unknown resolution suggestion: {suggestion}")
    with transaction(database) as connection:
        updated = connection.execute(
            "UPDATE contradiction_items SET suggested_resolution = ? "
            "WHERE digest_id = ? AND memory_id_a = ? AND memory_id_b = ? "
            "AND resolution IS NULL",
            (suggestion, digest_id, memory_id_a, memory_id_b),
        )
        if updated.rowcount != 1:
            raise LookupError(digest_id)


def resolve(
    database: Database,
    digest_id: str,
    *,
    memory_id_a: str,
    memory_id_b: str,
    resolution: str,
    trace_id: str,
) -> DigestItem:
    """Apply one operator resolution in one transaction (Phase 8 §5.1).

    ``superseded_a``/``superseded_b`` close the losing row through the
    supersession contract's closure with the survivor as superseder;
    ``kept_both`` records the decision only. There is no third mutation
    path and never a deletion here.
    """
    if resolution not in RESOLUTIONS:
        raise ValueError(f"unknown resolution: {resolution}")
    now = utc_now()
    with transaction(database) as connection:
        item_row = connection.execute(
            "SELECT * FROM contradiction_items WHERE digest_id = ? "
            "AND memory_id_a = ? AND memory_id_b = ?",
            (digest_id, memory_id_a, memory_id_b),
        ).fetchone()
        if item_row is None:
            raise LookupError(digest_id)
        if item_row["resolution"] is not None:
            raise ValueError("contradiction item is already resolved")
        if resolution != "kept_both":
            loser_id = memory_id_a if resolution == "superseded_a" else memory_id_b
            winner_id = memory_id_b if resolution == "superseded_a" else memory_id_a
            loser = connection.execute(
                "SELECT * FROM memories WHERE memory_id = ? AND valid_until IS NULL "
                "AND tombstoned = 0",
                (loser_id,),
            ).fetchone()
            if loser is None:
                raise ValueError("losing memory is no longer current")
            connection.execute(
                "UPDATE memories SET valid_until = ? WHERE memory_id = ?", (now, loser_id)
            )
            connection.execute("DELETE FROM memories_vec WHERE memory_id = ?", (loser_id,))
            events.append(
                connection,
                trace_id=trace_id,
                event_type="memory_superseded",
                payload={
                    "memory_id": winner_id,
                    "supersedes": loser_id,
                    "subject_key": loser["subject_key"],
                },
            )
        connection.execute(
            "UPDATE contradiction_items SET resolution = ? WHERE digest_id = ? "
            "AND memory_id_a = ? AND memory_id_b = ?",
            (resolution, digest_id, memory_id_a, memory_id_b),
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="contradiction_resolved",
            payload={
                "digest_id": digest_id,
                "memory_id_a": memory_id_a,
                "memory_id_b": memory_id_b,
                "resolution": resolution,
            },
        )
        unresolved = connection.execute(
            "SELECT 1 FROM contradiction_items WHERE digest_id = ? AND resolution IS NULL LIMIT 1",
            (digest_id,),
        ).fetchone()
        if unresolved is None:
            connection.execute(
                "UPDATE contradiction_digests SET status = 'reviewed', reviewed_at = ? "
                "WHERE digest_id = ?",
                (now, digest_id),
            )
        updated = connection.execute(
            "SELECT * FROM contradiction_items WHERE digest_id = ? "
            "AND memory_id_a = ? AND memory_id_b = ?",
            (digest_id, memory_id_a, memory_id_b),
        ).fetchone()
    return _item(updated)
