"""Provenance-first memory persistence and atomic supersession."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass

import sqlite_vec

from harness.ids import new_id, utc_now
from harness.store import core, events, jobs
from harness.store.db import Database, transaction

InjectionHook = Callable[[sqlite3.Connection], None]
MemoryWriteHook = Callable[[sqlite3.Connection, "Memory"], None]

_TRUST = {
    "assistant_claim": 1,
    "system_inference": 2,
    "tool_observation": 3,
    "external_document": 3,
    "external_feed": 3,
    "external_calendar": 3,
    "user_statement": 4,
}
EXTERNAL_SOURCE_TYPES = frozenset({"external_document", "external_feed", "external_calendar"})
PARTITIONS = ("personal", "work")


@dataclass(frozen=True, slots=True)
class Memory:
    memory_id: str
    type: str
    subject_key: str
    value: str
    source_type: str
    source_event_id: str | None
    source_span: str | None
    ingest_item_id: str | None
    injection_allowed: bool
    confidence: str
    valid_from: str
    valid_until: str | None
    expires_at: str | None
    supersedes: str | None
    pinned_by_user: bool
    sensitivity: str
    retention_policy: str
    tombstoned: bool
    created_at: str
    validity_class: str
    lifecycle_valid_until: str | None
    lifecycle_status: str
    partition: str


@dataclass(frozen=True, slots=True)
class WriteResult:
    status: str
    memory: Memory | None
    embed_job_id: str | None = None


@dataclass(frozen=True, slots=True)
class VectorMatch:
    memory: Memory
    distance: float


def _from_row(row: sqlite3.Row) -> Memory:
    return Memory(
        memory_id=row["memory_id"],
        type=row["type"],
        subject_key=row["subject_key"],
        value=row["value"],
        source_type=row["source_type"],
        source_event_id=row["source_event_id"],
        source_span=row["source_span"],
        ingest_item_id=row["ingest_item_id"],
        injection_allowed=bool(row["injection_allowed"]),
        confidence=row["confidence"],
        valid_from=row["valid_from"],
        valid_until=row["valid_until"],
        expires_at=row["expires_at"],
        supersedes=row["supersedes"],
        pinned_by_user=bool(row["pinned_by_user"]),
        sensitivity=row["sensitivity"],
        retention_policy=row["retention_policy"],
        tombstoned=bool(row["tombstoned"]),
        created_at=row["created_at"],
        validity_class=row["validity_class"],
        lifecycle_valid_until=row["lifecycle_valid_until"],
        lifecycle_status=row["lifecycle_status"],
        partition=row["partition"],
    )


def source_span_hash(source_span: str) -> str:
    return hashlib.sha256(source_span.encode("utf-8")).hexdigest()


def get(database: Database, memory_id: str) -> Memory:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM memories WHERE memory_id = ?", (memory_id,)
        ).fetchone()
    if row is None:
        raise LookupError(memory_id)
    return _from_row(row)


def list_current(database: Database) -> list[Memory]:
    now = utc_now()
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM memories WHERE valid_until IS NULL AND tombstoned = 0 "
            "AND (expires_at IS NULL OR expires_at > ?) ORDER BY created_at, memory_id",
            (now,),
        ).fetchall()
    return [_from_row(row) for row in rows]


def corpus_digest(database: Database) -> str:
    """Return a value that changes whenever retrieval's inputs could change.

    Deliberately a digest of every memory row rather than a watermark over
    chosen columns: expiry, supersession, tombstoning, pinning, partition and
    lifecycle edits all mutate rows in place without touching `created_at`, and
    a column list would go stale the next time the schema grows. Embedding
    presence is folded in separately because a memory becomes vector-rankable
    only once the embed job has written its row.

    Callers use this to decide whether a previous retrieval is still valid.
    The whole table is read, so it is only cheap while the corpus is small —
    4 ms over 303 rows on the deployment at 2026-08-01, against the 2.2 s
    retrieval it decides. Anything that would make this expensive should move
    to a maintained watermark instead.
    """
    digest = hashlib.sha256()
    with closing(database.connect()) as connection:
        for row in connection.execute("SELECT * FROM memories ORDER BY memory_id"):
            digest.update(repr(tuple(row)).encode())
        if _vector_table_exists(connection):
            digest.update(b"\0vec\0")
            for row in connection.execute("SELECT memory_id FROM memories_vec ORDER BY memory_id"):
                digest.update(str(row[0]).encode())
    return digest.hexdigest()


def list_core_eligible(database: Database, *, partition: str = "personal") -> list[Memory]:
    """Return current non-external memories eligible for automatic consolidation.

    Core blocks are partitioned exactly like the memories they summarize
    (BUILD_SPEC_PHASE8 §6.4), so eligibility is always scoped to one
    partition. With every shipped row at the default the filter is inert.
    """
    now = utc_now()
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM memories WHERE valid_until IS NULL AND tombstoned = 0 "
            "AND (expires_at IS NULL OR expires_at > ?) AND ingest_item_id IS NULL "
            "AND lifecycle_status = 'active' AND partition = ? "
            "AND NOT EXISTS (SELECT 1 FROM memory_artifacts a WHERE a.memory_id = memories.memory_id) "
            "ORDER BY created_at, memory_id",
            (now, partition),
        ).fetchall()
    return [_from_row(row) for row in rows]


def search_current(
    database: Database,
    query: str | None = None,
    *,
    lifecycle_status: str = "active",
    partition: str | None = None,
) -> list[Memory]:
    """List current memories, optionally using a literal substring search.

    ``lifecycle_status`` defaults to the active stage of the lifecycle; the
    explicit operator surface may pass ``"stale"``, ``"archived"``, or
    ``"all"`` to inspect swept or archived rows (BUILD_SPEC_PHASE8 §6.1).
    ``partition`` defaults to every partition: this is the operator surface,
    the one place §6.4 permits cross-partition visibility.
    """
    if lifecycle_status not in {"active", "stale", "archived", "all"}:
        raise ValueError(f"unknown lifecycle status filter: {lifecycle_status}")
    if partition is not None and partition not in PARTITIONS:
        raise ValueError(f"unknown partition filter: {partition}")
    lifecycle_clause = "" if lifecycle_status == "all" else "AND lifecycle_status = :lifecycle "
    parameters: dict[str, str] = {"now": utc_now(), "lifecycle": lifecycle_status}
    partition_clause = ""
    if partition is not None:
        partition_clause = "AND partition = :partition "
        parameters["partition"] = partition
    like_clause = ""
    if query:
        like_clause = "AND (value LIKE :pattern OR subject_key LIKE :pattern) "
        parameters["pattern"] = f"%{query}%"
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM memories WHERE valid_until IS NULL AND tombstoned = 0 "  # noqa: S608
            "AND (expires_at IS NULL OR expires_at > :now) "
            f"{lifecycle_clause}{partition_clause}{like_clause}"
            "ORDER BY created_at DESC, memory_id",
            parameters,
        ).fetchall()
    return [_from_row(row) for row in rows]


def scan_text_fields(database: Database) -> list[tuple[str, str, str, str]]:
    """Every row's (memory_id, value, source_span, subject_key), including
    superseded and tombstoned rows — for the zero-secrets gate sweep."""
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT memory_id, value, source_span, subject_key FROM memories "
            "ORDER BY created_at, memory_id"
        ).fetchall()
    return [
        (row["memory_id"], row["value"], row["source_span"] or "", row["subject_key"])
        for row in rows
    ]


def search_fts(database: Database, query: str) -> list[str]:
    now = utc_now()
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT m.memory_id FROM memories_fts f "
            "JOIN memories m ON m.rowid = f.rowid "
            "WHERE memories_fts MATCH ? AND m.valid_until IS NULL AND m.tombstoned = 0 "
            "AND (m.expires_at IS NULL OR m.expires_at > ?) "
            "ORDER BY rank, m.memory_id",
            (query, now),
        ).fetchall()
    return [row["memory_id"] for row in rows]


def lexical_rank(database: Database, match_query: str, limit: int) -> list[Memory]:
    """Return the raw top FTS ranking; policy filters run after fusion."""
    if not match_query or limit <= 0:
        return []
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT m.* FROM memories_fts f JOIN memories m ON m.rowid = f.rowid "
            "WHERE memories_fts MATCH ? ORDER BY rank, m.memory_id LIMIT ?",
            (match_query, limit),
        ).fetchall()
    return [_from_row(row) for row in rows]


def vector_rank(database: Database, embedding: list[float], limit: int) -> list[Memory]:
    """Return the raw sqlite-vec KNN ranking; policy filters run after fusion."""
    return [match.memory for match in vector_matches(database, embedding, limit)]


def vector_matches(database: Database, embedding: list[float], limit: int) -> list[VectorMatch]:
    """Return raw KNN memories with their L2 distance, nearest first."""
    if not embedding or limit <= 0:
        return []
    with closing(database.connect()) as connection:
        hits = connection.execute(
            "SELECT memory_id, distance FROM memories_vec WHERE embedding MATCH ? AND k = ? "
            "ORDER BY distance",
            (sqlite_vec.serialize_float32(embedding), limit),
        ).fetchall()
        if not hits:
            return []
        ids = [row["memory_id"] for row in hits]
        placeholders = ",".join("?" for _ in ids)
        rows = connection.execute(
            f"SELECT * FROM memories WHERE memory_id IN ({placeholders})",  # noqa: S608
            ids,
        ).fetchall()
    by_id = {row["memory_id"]: _from_row(row) for row in rows}
    return [
        VectorMatch(by_id[row["memory_id"]], float(row["distance"]))
        for row in hits
        if row["memory_id"] in by_id
    ]


def write_embedding(
    database: Database,
    memory_id: str,
    embedding: list[float],
    *,
    dimension: int,
) -> bool:
    """Write an embedding only while its memory remains current and valid."""
    if len(embedding) != dimension:
        raise ValueError(f"embedding has dimension {len(embedding)}, expected {dimension}")
    with transaction(database) as connection:
        current = connection.execute(
            "SELECT 1 FROM memories WHERE memory_id = ? AND valid_until IS NULL AND tombstoned = 0 "
            "AND (expires_at IS NULL OR expires_at > ?)",
            (memory_id, utc_now()),
        ).fetchone()
        if current is None:
            return False
        connection.execute("DELETE FROM memories_vec WHERE memory_id = ?", (memory_id,))
        connection.execute(
            "INSERT INTO memories_vec(memory_id, embedding) VALUES (?, ?)",
            (memory_id, sqlite_vec.serialize_float32(embedding)),
        )
    return True


def has_embedding(database: Database, memory_id: str) -> bool:
    with closing(database.connect()) as connection:
        return (
            connection.execute(
                "SELECT 1 FROM memories_vec WHERE memory_id = ?", (memory_id,)
            ).fetchone()
            is not None
        )


def list_expiry_due(database: Database, *, now: str) -> list[Memory]:
    """Rows whose lifecycle horizon has passed and that are still active.

    Supersession-closed rows (``valid_until`` set) and tombstoned rows are
    excluded: expiry never reinterprets the supersession or deletion
    contracts (BUILD_SPEC_PHASE8 §5.1).
    """
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM memories WHERE lifecycle_status = 'active' "
            "AND lifecycle_valid_until IS NOT NULL AND lifecycle_valid_until <= ? "
            "AND valid_until IS NULL AND tombstoned = 0 ORDER BY created_at, memory_id",
            (now,),
        ).fetchall()
    return [_from_row(row) for row in rows]


def set_lifecycle_status(
    database: Database,
    memory_id: str,
    status: str,
    *,
    trace_id: str,
    event_type: str,
    expected_status: str | None = None,
) -> Memory:
    """Flip one row's lifecycle status with its event in one transaction.

    A status flip only: content, embeddings, ``valid_until``, and the
    tombstone flag are never touched here.
    """
    if status not in {"active", "stale", "archived"}:
        raise ValueError(f"unknown lifecycle status: {status}")
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM memories WHERE memory_id = ? AND tombstoned = 0", (memory_id,)
        ).fetchone()
        if row is None:
            raise LookupError(memory_id)
        if expected_status is not None and row["lifecycle_status"] != expected_status:
            raise LookupError(memory_id)
        connection.execute(
            "UPDATE memories SET lifecycle_status = ? WHERE memory_id = ?",
            (status, memory_id),
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type=event_type,
            payload={
                "memory_id": memory_id,
                "validity_class": row["validity_class"],
                "lifecycle_status": status,
            },
        )
        updated = connection.execute(
            "SELECT * FROM memories WHERE memory_id = ?", (memory_id,)
        ).fetchone()
    return _from_row(updated)


def set_partition(database: Database, memory_id: str, partition: str, *, trace_id: str) -> Memory:
    """Reassign one memory's partition with its audit event in one transaction.

    A label change only: content, embeddings, ``valid_until``, lifecycle
    status, and the tombstone flag are never touched. §6.4 makes this the
    only correction path for a misassignment, and its callers are the
    operator API and CLI alone.
    """
    if partition not in PARTITIONS:
        raise ValueError(f"unknown partition: {partition}")
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM memories WHERE memory_id = ? AND tombstoned = 0", (memory_id,)
        ).fetchone()
        if row is None:
            raise LookupError(memory_id)
        connection.execute(
            "UPDATE memories SET partition = ? WHERE memory_id = ?", (partition, memory_id)
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="memory_partition_set",
            payload={
                "memory_id": memory_id,
                "partition": partition,
                "previous_partition": row["partition"],
            },
        )
        updated = connection.execute(
            "SELECT * FROM memories WHERE memory_id = ?", (memory_id,)
        ).fetchone()
    return _from_row(updated)


def lifecycle_counts(database: Database, *, now: str, due_horizon: str) -> dict[str, object]:
    """Shape-only lifecycle counts for the operator expiry report."""
    counts: dict[str, dict[str, int]] = {}
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT validity_class, lifecycle_status, COUNT(*) AS n FROM memories "
            "WHERE tombstoned = 0 AND valid_until IS NULL "
            "GROUP BY validity_class, lifecycle_status"
        ).fetchall()
        due_soon = connection.execute(
            "SELECT COUNT(*) FROM memories WHERE lifecycle_status = 'active' "
            "AND lifecycle_valid_until IS NOT NULL AND lifecycle_valid_until > ? "
            "AND lifecycle_valid_until <= ? AND valid_until IS NULL AND tombstoned = 0",
            (now, due_horizon),
        ).fetchone()[0]
    for row in rows:
        counts.setdefault(row["validity_class"], {})[row["lifecycle_status"]] = row["n"]
    return {"counts": counts, "due_soon": int(due_soon)}


def record_tombstone_in_transaction(
    connection: sqlite3.Connection, *, subject_key: str, source_span: str, now: str
) -> None:
    """Record that this subject/span pair was deleted, so re-extraction skips it.

    Connection-taking because a tombstone is only ever written as part of the
    deletion contract, which is one transaction by §7.3. The standalone wrapper
    this replaced was never called, and both real deletion paths had inlined
    the statement instead — with `OR REPLACE`, which is the semantics kept here
    so deleting the same span twice refreshes `deleted_at` rather than keeping
    the first deletion's.
    """
    connection.execute(
        "INSERT OR REPLACE INTO tombstones(subject_key, source_span_hash, deleted_at) "
        "VALUES (?, ?, ?)",
        (subject_key, source_span_hash(source_span), now),
    )


def tombstone_exists(database: Database, subject_key: str, source_span: str) -> bool:
    with closing(database.connect()) as connection:
        return (
            connection.execute(
                "SELECT 1 FROM tombstones WHERE subject_key = ? AND source_span_hash = ?",
                (subject_key, source_span_hash(source_span)),
            ).fetchone()
            is not None
        )


def _vector_table_exists(connection: sqlite3.Connection) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'memories_vec'"
        ).fetchone()
        is not None
    )


def _insert(
    connection: sqlite3.Connection,
    *,
    memory_id: str,
    subject_key: str,
    value: str,
    memory_type: str,
    source_type: str,
    confidence: str,
    source_span: str,
    source_event_id: str | None,
    ingest_item_id: str | None,
    injection_allowed: bool,
    supersedes: str | None,
    pinned_by_user: bool,
    sensitivity: str,
    now: str,
    expires_at: str | None = None,
    retention_policy: str = "default",
    validity_class: str = "durable",
    lifecycle_valid_until: str | None = None,
    partition: str = "personal",
) -> Memory:
    connection.execute(
        "INSERT INTO memories "
        "(memory_id, type, subject_key, value, source_type, source_event_id, source_span, "
        "ingest_item_id, injection_allowed, confidence, valid_from, expires_at, supersedes, "
        "pinned_by_user, sensitivity, retention_policy, created_at, "
        "validity_class, lifecycle_valid_until, partition) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            memory_id,
            memory_type,
            subject_key,
            value,
            source_type,
            source_event_id,
            source_span,
            ingest_item_id,
            int(injection_allowed),
            confidence,
            now,
            expires_at,
            supersedes,
            int(pinned_by_user),
            sensitivity,
            retention_policy,
            now,
            validity_class,
            lifecycle_valid_until,
            partition,
        ),
    )
    row = connection.execute("SELECT * FROM memories WHERE memory_id = ?", (memory_id,)).fetchone()
    return _from_row(row)


def write_candidate(
    database: Database,
    *,
    subject_key: str,
    value: str,
    memory_type: str,
    source_type: str,
    confidence: str,
    source_span: str,
    source_event_id: str | None,
    trace_id: str,
    session_id: str | None,
    ingest_item_id: str | None = None,
    sensitivity: str = "personal",
    pinned_by_user: bool = False,
    allow_pinned_supersession: bool = False,
    expected_current_id: str | None = None,
    after_old_update: InjectionHook | None = None,
    expires_at: str | None = None,
    retention_policy: str = "default",
    validity_class: str = "durable",
    lifecycle_valid_until: str | None = None,
    partition: str = "personal",
    after_write: MemoryWriteHook | None = None,
) -> WriteResult:
    """Write, supersede, conflict, or suppress one candidate in one transaction."""
    memory_id = new_id("mem")
    now = utc_now()
    span_hash = source_span_hash(source_span)
    with transaction(database) as connection:
        is_external = source_type in EXTERNAL_SOURCE_TYPES
        if is_external:
            if confidence != "inferred":
                raise ValueError("external memory confidence cannot exceed inferred")
            if ingest_item_id is None:
                raise ValueError("external memory provenance is required")
            item = connection.execute(
                "SELECT 1 FROM ingest_items WHERE item_id = ? AND tombstoned_at IS NULL",
                (ingest_item_id,),
            ).fetchone()
            if item is None:
                raise ValueError("external memory provenance is invalid")
        elif ingest_item_id is not None:
            raise ValueError("external provenance is invalid for non-external memory")

        tombstone = connection.execute(
            "SELECT 1 FROM tombstones WHERE subject_key = ? AND source_span_hash = ?",
            (subject_key, span_hash),
        ).fetchone()
        if tombstone is not None:
            return WriteResult(status="tombstoned", memory=None)

        old_row = connection.execute(
            "SELECT * FROM memories WHERE subject_key = ? "
            "AND valid_until IS NULL AND tombstoned = 0 ORDER BY created_at DESC LIMIT 1",
            (subject_key,),
        ).fetchone()
        old = _from_row(old_row) if old_row is not None else None
        if expected_current_id is not None and (
            old is None or old.memory_id != expected_current_id
        ):
            raise LookupError(expected_current_id)
        if (
            old is not None
            and old.value == value
            and old.source_span == source_span
            and old.source_type == source_type
        ):
            if old.expires_at != expires_at or old.retention_policy != retention_policy:
                connection.execute(
                    "UPDATE memories SET expires_at = ?, retention_policy = ? WHERE memory_id = ?",
                    (expires_at, retention_policy, old.memory_id),
                )
                old = _from_row(
                    connection.execute(
                        "SELECT * FROM memories WHERE memory_id = ?", (old.memory_id,)
                    ).fetchone()
                )
            if after_write is not None:
                after_write(connection, old)
            return WriteResult(status="duplicate", memory=old)
        if old is not None and (
            (old.pinned_by_user and not allow_pinned_supersession)
            or _TRUST[old.source_type] > _TRUST[source_type]
        ):
            reason = "pinned_existing" if old.pinned_by_user else "higher_trust_existing"
            events.append(
                connection,
                trace_id=trace_id,
                session_id=session_id,
                event_type="memory_conflict",
                payload={
                    "existing_memory_id": old.memory_id,
                    "reason": reason,
                    "subject_key": subject_key,
                },
            )
            return WriteResult(status="conflict", memory=old)

        if old is not None:
            connection.execute(
                "UPDATE memories SET valid_until = ? WHERE memory_id = ?",
                (now, old.memory_id),
            )
            if _vector_table_exists(connection):
                connection.execute("DELETE FROM memories_vec WHERE memory_id = ?", (old.memory_id,))
            if after_old_update is not None:
                after_old_update(connection)

        memory = _insert(
            connection,
            memory_id=memory_id,
            subject_key=subject_key,
            value=value,
            memory_type=memory_type,
            source_type=source_type,
            confidence=confidence,
            source_span=source_span,
            source_event_id=source_event_id,
            ingest_item_id=ingest_item_id,
            injection_allowed=True,
            supersedes=old.memory_id if old else None,
            pinned_by_user=pinned_by_user,
            sensitivity=sensitivity,
            now=now,
            expires_at=expires_at,
            retention_policy=retention_policy,
            validity_class=validity_class,
            lifecycle_valid_until=lifecycle_valid_until,
            partition=partition,
        )
        if after_write is not None:
            after_write(connection, memory)
        event_type = "memory_superseded" if old else "memory_written"
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type=event_type,
            payload={
                "memory_id": memory.memory_id,
                "subject_key": subject_key,
                **({"supersedes": old.memory_id} if old else {}),
            },
        )
        embed_job_id = jobs.enqueue_in_transaction(
            connection,
            kind="embed",
            payload={"memory_id": memory.memory_id},
        )
    return WriteResult(
        status="superseded" if old else "written",
        memory=memory,
        embed_job_id=embed_job_id,
    )


def write_external_candidate_in_transaction(
    connection: sqlite3.Connection,
    *,
    subject_key: str,
    value: str,
    memory_type: str,
    source_type: str,
    source_span: str,
    ingest_item_id: str,
    sensitivity: str,
    trace_id: str,
    session_id: str | None,
    validity_class: str = "durable",
    lifecycle_valid_until: str | None = None,
) -> WriteResult:
    """Write one contained external candidate inside contract 13's transaction.

    Unlike the chat write path, a contradiction is retained as a parallel,
    non-injectable memory so a human can inspect its provenance. It never
    supersedes the human row.
    """
    if source_type not in EXTERNAL_SOURCE_TYPES:
        raise ValueError("external memory source type is required")
    item = connection.execute(
        "SELECT 1 FROM ingest_items WHERE item_id = ? AND tombstoned_at IS NULL",
        (ingest_item_id,),
    ).fetchone()
    if item is None:
        raise ValueError("external memory provenance is invalid")
    if memory_type not in {"semantic", "episodic"}:
        raise ValueError("external procedural memory is forbidden")

    span_hash = source_span_hash(source_span)
    tombstone = connection.execute(
        "SELECT 1 FROM tombstones WHERE subject_key = ? AND source_span_hash = ?",
        (subject_key, span_hash),
    ).fetchone()
    if tombstone is not None:
        return WriteResult(status="tombstoned", memory=None)

    old_row = connection.execute(
        "SELECT * FROM memories WHERE subject_key = ? AND valid_until IS NULL "
        "AND tombstoned = 0 ORDER BY CASE WHEN source_type = 'user_statement' THEN 0 "
        "WHEN pinned_by_user = 1 THEN 1 ELSE 2 END, created_at DESC LIMIT 1",
        (subject_key,),
    ).fetchone()
    old = _from_row(old_row) if old_row is not None else None
    if old is not None and old.value == value:
        return WriteResult(status="duplicate", memory=old)

    now = utc_now()
    if old is not None and (old.source_type == "user_statement" or old.pinned_by_user):
        memory = _insert(
            connection,
            memory_id=new_id("mem"),
            subject_key=subject_key,
            value=value,
            memory_type=memory_type,
            source_type=source_type,
            confidence="inferred",
            source_span=source_span,
            source_event_id=None,
            ingest_item_id=ingest_item_id,
            injection_allowed=False,
            supersedes=None,
            pinned_by_user=False,
            sensitivity=sensitivity,
            now=now,
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="memory_conflict",
            payload={
                "existing_memory_id": old.memory_id,
                "external_memory_id": memory.memory_id,
                "reason": "human_existing",
                "subject_key": subject_key,
            },
        )
        return WriteResult(status="contradiction", memory=memory)

    if old is not None:
        connection.execute(
            "UPDATE memories SET valid_until = ? WHERE memory_id = ?",
            (now, old.memory_id),
        )
        if _vector_table_exists(connection):
            connection.execute("DELETE FROM memories_vec WHERE memory_id = ?", (old.memory_id,))

    memory = _insert(
        connection,
        memory_id=new_id("mem"),
        subject_key=subject_key,
        value=value,
        memory_type=memory_type,
        source_type=source_type,
        confidence="inferred",
        source_span=source_span,
        source_event_id=None,
        ingest_item_id=ingest_item_id,
        injection_allowed=True,
        supersedes=old.memory_id if old is not None else None,
        pinned_by_user=False,
        sensitivity=sensitivity,
        now=now,
        # Defaulted, so a caller that does not classify writes exactly what it
        # wrote before Phase 8 reached this path (2026-08-17).
        validity_class=validity_class,
        lifecycle_valid_until=lifecycle_valid_until,
    )
    events.append(
        connection,
        trace_id=trace_id,
        session_id=session_id,
        event_type="memory_superseded" if old is not None else "memory_written",
        payload={
            "memory_id": memory.memory_id,
            "subject_key": subject_key,
            **({"supersedes": old.memory_id} if old is not None else {}),
        },
    )
    job_id = jobs.enqueue_in_transaction(
        connection,
        kind="embed",
        payload={"memory_id": memory.memory_id},
    )
    return WriteResult(
        status="superseded" if old is not None else "written",
        memory=memory,
        embed_job_id=job_id,
    )


def update_pin(
    database: Database,
    memory_id: str,
    pinned: bool,
    *,
    trace_id: str,
) -> Memory:
    with transaction(database) as connection:
        updated = connection.execute(
            "UPDATE memories SET pinned_by_user = ? WHERE memory_id = ? "
            "AND valid_until IS NULL AND tombstoned = 0",
            (int(pinned), memory_id),
        )
        if updated.rowcount != 1:
            raise LookupError(memory_id)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="memory_pin_changed",
            payload={"memory_id": memory_id, "pinned": pinned},
        )
        row = connection.execute(
            "SELECT * FROM memories WHERE memory_id = ?", (memory_id,)
        ).fetchone()
    return _from_row(row)


def promote_external_as_user_in_transaction(
    connection: sqlite3.Connection,
    memory_id: str,
    *,
    trace_id: str,
) -> Memory:
    """Create a human-authored reviewed copy without external-over-human supersession."""
    row = connection.execute(
        "SELECT * FROM memories WHERE memory_id = ? AND ingest_item_id IS NOT NULL "
        "AND valid_until IS NULL AND tombstoned = 0",
        (memory_id,),
    ).fetchone()
    if row is None:
        raise LookupError(memory_id)
    external = _from_row(row)
    old_row = connection.execute(
        "SELECT * FROM memories WHERE subject_key = ? AND memory_id != ? "
        "AND source_type = 'user_statement' AND valid_until IS NULL AND tombstoned = 0 "
        "ORDER BY created_at DESC LIMIT 1",
        (external.subject_key, memory_id),
    ).fetchone()
    old = _from_row(old_row) if old_row is not None else None
    now = utc_now()
    for current_id in (memory_id, old.memory_id if old is not None else None):
        if current_id is None:
            continue
        connection.execute(
            "UPDATE memories SET valid_until = ? WHERE memory_id = ?", (now, current_id)
        )
        if _vector_table_exists(connection):
            connection.execute("DELETE FROM memories_vec WHERE memory_id = ?", (current_id,))
    promoted = _insert(
        connection,
        memory_id=new_id("mem"),
        subject_key=external.subject_key,
        value=external.value,
        memory_type=external.type,
        source_type="user_statement",
        confidence="confirmed",
        source_span=external.source_span or external.value,
        source_event_id=None,
        ingest_item_id=None,
        injection_allowed=True,
        supersedes=old.memory_id if old is not None else external.memory_id,
        pinned_by_user=False,
        sensitivity=external.sensitivity,
        now=now,
        # Promotion changes trust, never partition membership.
        partition=external.partition,
    )
    events.append(
        connection,
        trace_id=trace_id,
        event_type="memory_superseded",
        payload={
            "memory_id": promoted.memory_id,
            "reviewed_external_memory_id": external.memory_id,
            "subject_key": promoted.subject_key,
            "supersedes": promoted.supersedes,
        },
    )
    jobs.enqueue_in_transaction(
        connection,
        kind="embed",
        payload={"memory_id": promoted.memory_id},
    )
    return promoted


def tombstone_in_transaction(
    connection: sqlite3.Connection,
    memory_id: str,
    *,
    trace_id: str,
    session_id: str | None = None,
) -> None:
    """Apply the deletion contract inside a caller-owned transaction."""
    row = connection.execute(
        "SELECT rowid, * FROM memories WHERE memory_id = ? AND tombstoned = 0",
        (memory_id,),
    ).fetchone()
    if row is None:
        raise LookupError(memory_id)
    subject_key = row["subject_key"]
    source_span = row["source_span"] or ""
    now = utc_now()
    connection.execute(
        "UPDATE memories SET value = '', source_span = NULL, tombstoned = 1 WHERE memory_id = ?",
        (memory_id,),
    )
    connection.execute(
        "UPDATE memory_artifacts SET disabled_at = COALESCE(disabled_at, ?), updated_at = ? "
        "WHERE memory_id = ?",
        (now, now, memory_id),
    )
    record_tombstone_in_transaction(
        connection, subject_key=subject_key, source_span=source_span, now=now
    )
    if row["ingest_item_id"] is not None:
        connection.execute(
            "UPDATE ingest_items SET tombstoned_at = COALESCE(tombstoned_at, ?) WHERE item_id = ?",
            (now, row["ingest_item_id"]),
        )
    connection.execute(
        "INSERT INTO memories_fts(memories_fts, rowid, value, subject_key) "
        "VALUES ('delete', ?, '', ?)",
        (row["rowid"], subject_key),
    )
    if _vector_table_exists(connection):
        connection.execute("DELETE FROM memories_vec WHERE memory_id = ?", (memory_id,))
    core.scrub_for_deletion_in_transaction(
        connection,
        deleted_value=row["value"],
        subject_key=subject_key,
        trace_id=trace_id,
        partition=row["partition"],
    )
    events.append(
        connection,
        trace_id=trace_id,
        session_id=session_id,
        event_type="memory_deleted",
        payload={"memory_id": memory_id, "subject_key": subject_key},
    )
    active_consolidation = connection.execute(
        "SELECT 1 FROM jobs WHERE kind = 'consolidate' AND status IN ('queued', 'running') LIMIT 1"
    ).fetchone()
    if active_consolidation is None:
        session_count = connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        jobs.enqueue_in_transaction(
            connection,
            kind="consolidate",
            payload={"reason": "memory_deleted", "session_count": session_count},
        )


def delete(
    database: Database,
    memory_id: str,
    *,
    trace_id: str,
    session_id: str | None = None,
    after_record_update: InjectionHook | None = None,
) -> None:
    """Erase and tombstone a memory with all index changes in one transaction."""
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT rowid, * FROM memories WHERE memory_id = ? AND tombstoned = 0",
            (memory_id,),
        ).fetchone()
        if row is None:
            raise LookupError(memory_id)
        subject_key = row["subject_key"]
        source_span = row["source_span"] or ""
        # One timestamp for the whole deletion: it is a single atomic contract
        # (§7.3), so the tombstone, the artifact disable, and the ingest-item
        # mark must not be able to disagree about when it happened.
        now = utc_now()
        connection.execute(
            "UPDATE memories SET value = '', source_span = NULL, tombstoned = 1 "
            "WHERE memory_id = ?",
            (memory_id,),
        )
        connection.execute(
            "UPDATE memory_artifacts SET disabled_at = COALESCE(disabled_at, ?), updated_at = ? "
            "WHERE memory_id = ?",
            (now, now, memory_id),
        )
        if after_record_update is not None:
            after_record_update(connection)
        record_tombstone_in_transaction(
            connection, subject_key=subject_key, source_span=source_span, now=now
        )
        if row["ingest_item_id"] is not None:
            connection.execute(
                "UPDATE ingest_items SET tombstoned_at = COALESCE(tombstoned_at, ?) "
                "WHERE item_id = ?",
                (now, row["ingest_item_id"]),
            )
        # The update trigger inserted the blank new content row; remove that
        # row explicitly so no FTS entry remains for a tombstoned memory.
        connection.execute(
            "INSERT INTO memories_fts(memories_fts, rowid, value, subject_key) "
            "VALUES ('delete', ?, '', ?)",
            (row["rowid"], subject_key),
        )
        if _vector_table_exists(connection):
            connection.execute("DELETE FROM memories_vec WHERE memory_id = ?", (memory_id,))
        core.scrub_for_deletion_in_transaction(
            connection,
            deleted_value=row["value"],
            subject_key=subject_key,
            trace_id=trace_id,
            partition=row["partition"],
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="memory_deleted",
            payload={"memory_id": memory_id, "subject_key": subject_key},
        )
        active_consolidation = connection.execute(
            "SELECT 1 FROM jobs WHERE kind = 'consolidate' "
            "AND status IN ('queued', 'running') LIMIT 1"
        ).fetchone()
        if active_consolidation is None:
            session_count = connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            jobs.enqueue_in_transaction(
                connection,
                kind="consolidate",
                payload={"reason": "memory_deleted", "session_count": session_count},
            )
