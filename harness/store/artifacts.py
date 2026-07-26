"""Structured artifact metadata and provenance links for distilled memories."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from harness.ids import utc_now
from harness.serialization import canonical_json
from harness.store.db import Database


@dataclass(frozen=True, slots=True)
class MemoryArtifact:
    memory_id: str
    artifact_key: str
    artifact_type: str
    tool_id: str
    metadata: dict[str, Any]
    distiller_version: int
    observed_at: str
    disabled_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class ArtifactSource:
    memory_id: str
    source_kind: str
    source_id: str
    support_role: str
    created_at: str


def _artifact(row: sqlite3.Row) -> MemoryArtifact:
    return MemoryArtifact(
        memory_id=row["memory_id"],
        artifact_key=row["artifact_key"],
        artifact_type=row["artifact_type"],
        tool_id=row["tool_id"],
        metadata=json.loads(row["metadata"]),
        distiller_version=row["distiller_version"],
        observed_at=row["observed_at"],
        disabled_at=row["disabled_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _source(row: sqlite3.Row) -> ArtifactSource:
    return ArtifactSource(**dict(row))


def get_for_memory(database: Database, memory_id: str) -> MemoryArtifact | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM memory_artifacts WHERE memory_id = ?", (memory_id,)
        ).fetchone()
    return _artifact(row) if row is not None else None


def get_for_memories(database: Database, memory_ids: list[str]) -> dict[str, MemoryArtifact]:
    """Load artifact metadata for a candidate set in one connection."""
    if not memory_ids:
        return {}
    placeholders = ",".join("?" for _ in memory_ids)
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM memory_artifacts WHERE memory_id IN ({placeholders})",  # noqa: S608
            memory_ids,
        ).fetchall()
    return {row["memory_id"]: _artifact(row) for row in rows}


def get_by_key(database: Database, artifact_key: str) -> MemoryArtifact | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM memory_artifacts WHERE artifact_key = ?", (artifact_key,)
        ).fetchone()
    return _artifact(row) if row is not None else None


def list_sources(database: Database, memory_id: str) -> list[ArtifactSource]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM memory_artifact_sources WHERE memory_id = ? "
            "ORDER BY created_at, source_kind, source_id, support_role",
            (memory_id,),
        ).fetchall()
    return [_source(row) for row in rows]


def upsert_in_transaction(
    connection: sqlite3.Connection,
    *,
    memory_id: str,
    artifact_key: str,
    artifact_type: str,
    tool_id: str,
    metadata: dict[str, Any],
    distiller_version: int,
    observed_at: str,
    sources: list[tuple[str, str, str]],
) -> None:
    """Bind one current memory to an artifact and its source records atomically."""
    now = utc_now()
    encoded = canonical_json(metadata)
    connection.execute(
        "INSERT INTO memory_artifacts(memory_id, artifact_key, artifact_type, tool_id, metadata, "
        "distiller_version, observed_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(artifact_key) DO UPDATE SET memory_id = excluded.memory_id, "
        "artifact_type = excluded.artifact_type, tool_id = excluded.tool_id, "
        "metadata = excluded.metadata, distiller_version = excluded.distiller_version, "
        "observed_at = excluded.observed_at, updated_at = excluded.updated_at",
        (
            memory_id,
            artifact_key,
            artifact_type,
            tool_id,
            encoded,
            distiller_version,
            observed_at,
            now,
            now,
        ),
    )
    for source_kind, source_id, support_role in sources:
        connection.execute(
            "INSERT OR IGNORE INTO memory_artifact_sources"
            "(memory_id, source_kind, source_id, support_role, created_at) VALUES (?, ?, ?, ?, ?)",
            (memory_id, source_kind, source_id, support_role, now),
        )


def reference_metadata(artifact: MemoryArtifact) -> dict[str, str]:
    """Return only machine-reference fields safe and useful in agent context."""
    allowed = ("provider_event_id", "start", "end", "status", "timezone")
    return {
        key: str(artifact.metadata[key])
        for key in allowed
        if artifact.metadata.get(key) not in (None, "")
    }


def disable_for_memory_in_transaction(
    connection: sqlite3.Connection, memory_id: str, *, disabled_at: str
) -> None:
    connection.execute(
        "UPDATE memory_artifacts SET disabled_at = COALESCE(disabled_at, ?), updated_at = ? "
        "WHERE memory_id = ?",
        (disabled_at, disabled_at, memory_id),
    )
