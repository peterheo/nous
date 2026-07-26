"""Storage primitives for durable LangGraph checkpoints.

This module intentionally knows nothing about LangGraph. The adapter under
``harness.agent`` owns that dependency boundary and hands this store typed
byte payloads.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass

from harness.ids import utc_now
from harness.store.db import Database, transaction


@dataclass(frozen=True, slots=True)
class StoredCheckpoint:
    task_id: str
    checkpoint_ns: str
    checkpoint_id: str
    parent_checkpoint_id: str | None
    schema_version: int
    checkpoint_type: str
    checkpoint: bytes
    metadata_type: str
    metadata: bytes
    sequence: int


@dataclass(frozen=True, slots=True)
class StoredWrite:
    write_task_id: str
    task_path: str
    write_index: int
    channel: str
    value_type: str
    value: bytes


def _checkpoint(row) -> StoredCheckpoint:
    return StoredCheckpoint(
        task_id=row["task_id"],
        checkpoint_ns=row["checkpoint_ns"],
        checkpoint_id=row["checkpoint_id"],
        parent_checkpoint_id=row["parent_checkpoint_id"],
        schema_version=int(row["schema_version"]),
        checkpoint_type=row["checkpoint_type"],
        checkpoint=bytes(row["checkpoint"]),
        metadata_type=row["metadata_type"],
        metadata=bytes(row["metadata"]),
        sequence=int(row["sequence"]),
    )


def put(
    database: Database,
    *,
    task_id: str,
    checkpoint_ns: str,
    checkpoint_id: str,
    parent_checkpoint_id: str | None,
    schema_version: int,
    checkpoint_type: str,
    checkpoint: bytes,
    metadata_type: str,
    metadata: bytes,
) -> None:
    """Insert or replace one complete graph snapshot."""
    with transaction(database) as connection:
        connection.execute(
            "INSERT INTO graph_checkpoints("
            "task_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, schema_version, "
            "checkpoint_type, checkpoint, metadata_type, metadata, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(task_id, checkpoint_ns, checkpoint_id) DO UPDATE SET "
            "parent_checkpoint_id = excluded.parent_checkpoint_id, "
            "schema_version = excluded.schema_version, "
            "checkpoint_type = excluded.checkpoint_type, checkpoint = excluded.checkpoint, "
            "metadata_type = excluded.metadata_type, metadata = excluded.metadata",
            (
                task_id,
                checkpoint_ns,
                checkpoint_id,
                parent_checkpoint_id,
                schema_version,
                checkpoint_type,
                checkpoint,
                metadata_type,
                metadata,
                utc_now(),
            ),
        )


def put_writes(
    database: Database,
    *,
    task_id: str,
    checkpoint_ns: str,
    checkpoint_id: str,
    writes: Iterable[StoredWrite],
) -> None:
    """Persist node writes with LangGraph's overwrite/idempotency semantics."""
    with transaction(database) as connection:
        for write in writes:
            values = (
                task_id,
                checkpoint_ns,
                checkpoint_id,
                write.write_task_id,
                write.task_path,
                write.write_index,
                write.channel,
                write.value_type,
                write.value,
            )
            if write.write_index < 0:
                connection.execute(
                    "INSERT INTO graph_checkpoint_writes("
                    "task_id, checkpoint_ns, checkpoint_id, write_task_id, task_path, "
                    "write_index, channel, value_type, value"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT("
                    "task_id, checkpoint_ns, checkpoint_id, write_task_id, write_index"
                    ") DO UPDATE SET task_path = excluded.task_path, channel = excluded.channel, "
                    "value_type = excluded.value_type, value = excluded.value",
                    values,
                )
            else:
                connection.execute(
                    "INSERT OR IGNORE INTO graph_checkpoint_writes("
                    "task_id, checkpoint_ns, checkpoint_id, write_task_id, task_path, "
                    "write_index, channel, value_type, value"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    values,
                )


def get(
    database: Database,
    *,
    task_id: str,
    checkpoint_ns: str,
    checkpoint_id: str | None = None,
) -> StoredCheckpoint | None:
    with closing(database.connect()) as connection:
        if checkpoint_id is None:
            row = connection.execute(
                "SELECT * FROM graph_checkpoints "
                "WHERE task_id = ? AND checkpoint_ns = ? "
                "ORDER BY sequence DESC LIMIT 1",
                (task_id, checkpoint_ns),
            ).fetchone()
        else:
            row = connection.execute(
                "SELECT * FROM graph_checkpoints "
                "WHERE task_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?",
                (task_id, checkpoint_ns, checkpoint_id),
            ).fetchone()
    return _checkpoint(row) if row is not None else None


def list_rows(
    database: Database,
    *,
    task_id: str | None,
    checkpoint_ns: str | None,
    checkpoint_id: str | None,
    before_checkpoint_id: str | None,
    limit: int | None = None,
) -> list[StoredCheckpoint]:
    clauses: list[str] = []
    parameters: list[object] = []
    if task_id is not None:
        clauses.append("task_id = ?")
        parameters.append(task_id)
    if checkpoint_ns is not None:
        clauses.append("checkpoint_ns = ?")
        parameters.append(checkpoint_ns)
    if checkpoint_id is not None:
        clauses.append("checkpoint_id = ?")
        parameters.append(checkpoint_id)
    if before_checkpoint_id is not None:
        before_clauses = ["checkpoint_id = ?"]
        before_parameters: list[object] = [before_checkpoint_id]
        if task_id is not None:
            before_clauses.append("task_id = ?")
            before_parameters.append(task_id)
        if checkpoint_ns is not None:
            before_clauses.append("checkpoint_ns = ?")
            before_parameters.append(checkpoint_ns)
        with closing(database.connect()) as connection:
            before_row = connection.execute(
                "SELECT sequence FROM graph_checkpoints "
                f"WHERE {' AND '.join(before_clauses)} LIMIT 1",  # noqa: S608
                before_parameters,
            ).fetchone()
        if before_row is None:
            return []
        clauses.append("sequence < ?")
        parameters.append(int(before_row["sequence"]))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    limit_clause = " LIMIT ?" if limit is not None else ""
    if limit is not None:
        parameters.append(limit)
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM graph_checkpoints {where} "  # noqa: S608
            f"ORDER BY sequence DESC{limit_clause}",
            parameters,
        ).fetchall()
    return [_checkpoint(row) for row in rows]


def list_writes(
    database: Database,
    *,
    task_id: str,
    checkpoint_ns: str,
    checkpoint_id: str,
) -> list[StoredWrite]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM graph_checkpoint_writes "
            "WHERE task_id = ? AND checkpoint_ns = ? AND checkpoint_id = ? "
            "ORDER BY write_task_id, write_index",
            (task_id, checkpoint_ns, checkpoint_id),
        ).fetchall()
    return [
        StoredWrite(
            write_task_id=row["write_task_id"],
            task_path=row["task_path"],
            write_index=int(row["write_index"]),
            channel=row["channel"],
            value_type=row["value_type"],
            value=bytes(row["value"]),
        )
        for row in rows
    ]


def delete_thread(database: Database, task_id: str) -> None:
    with transaction(database) as connection:
        connection.execute("DELETE FROM graph_checkpoint_writes WHERE task_id = ?", (task_id,))
        connection.execute("DELETE FROM graph_checkpoints WHERE task_id = ?", (task_id,))
