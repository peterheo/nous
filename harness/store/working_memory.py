"""Task-scoped working memory: intermediate findings and tool results.

This table holds working knowledge, NOT durable facts. Nothing written here
may ever reach the `memories` table — see `memory/answers.py`'s free-text
rule and the migration header in `0027_working_memory.sql`.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from typing import Any

import sqlite_vec

from harness.config import estimate_tokens
from harness.ids import new_id, utc_now
from harness.store.db import Database, transaction


class WorkingEntryNotFoundError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class WorkingEntry:
    entry_id: str
    task_id: str
    session_id: str | None
    scope: str
    entry_type: str
    step_id: str | None
    action_id: str | None
    tool_id: str | None
    content: str
    content_hash: str | None
    metadata: dict[str, Any]
    token_estimate: int
    created_at: str


@dataclass(frozen=True, slots=True)
class VectorEntryMatch:
    entry: WorkingEntry
    distance: float


def _from_row(row: sqlite3.Row) -> WorkingEntry:
    return WorkingEntry(
        entry_id=row["entry_id"],
        task_id=row["task_id"],
        session_id=row["session_id"],
        scope=row["scope"],
        entry_type=row["entry_type"],
        step_id=row["step_id"],
        action_id=row["action_id"],
        tool_id=row["tool_id"],
        content=row["content"],
        content_hash=row["content_hash"],
        metadata=json.loads(row["metadata"]),
        token_estimate=row["token_estimate"],
        created_at=row["created_at"],
    )


# Scoped to the caller's own task, plus session-scoped entries from the
# named session (an entry escalated via `escalate_scope` stays visible past
# the task that wrote it, for the rest of that session).
_SCOPE_FILTER = "(task_id = ? OR (scope = 'session' AND session_id = ?))"


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def write(
    database: Database,
    *,
    task_id: str,
    session_id: str | None,
    scope: str,
    entry_type: str,
    content: str,
    step_id: str | None = None,
    action_id: str | None = None,
    tool_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    max_entries_per_task: int,
) -> WorkingEntry | None:
    """Write a working-memory entry, deduplicating repeated agent notes.

    An `agent_note` whose content already exists for this task is dropped and
    `None` returned, because the model re-emits the same note across
    consecutive decisions in a step. `tool_result` entries are deliberately
    never deduplicated — identical receipts from a retry are distinct events.
    """
    entry_id = new_id("wm")
    now = utc_now()
    token_estimate = estimate_tokens(content)
    meta_json = json.dumps(metadata or {})
    content_hash = _content_hash(content)

    with transaction(database) as connection:
        if entry_type == "agent_note":
            existing = connection.execute(
                "SELECT 1 FROM working_memory "
                "WHERE task_id = ? AND entry_type = 'agent_note' AND content_hash = ? "
                "LIMIT 1",
                (task_id, content_hash),
            ).fetchone()
            if existing is not None:
                return None
        connection.execute(
            "INSERT INTO working_memory "
            "(entry_id, task_id, session_id, scope, entry_type, step_id, "
            "action_id, tool_id, content, content_hash, metadata, token_estimate, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                entry_id,
                task_id,
                session_id,
                scope,
                entry_type,
                step_id,
                action_id,
                tool_id,
                content,
                content_hash,
                meta_json,
                token_estimate,
                now,
            ),
        )
        # Ring-buffer prune: keep only the newest max_entries_per_task
        # task-scoped entries. Session-scoped entries (escalated notes) are
        # never pruned by this path.
        connection.execute(
            "DELETE FROM working_memory "
            "WHERE task_id = ? AND scope = 'task' "
            "AND entry_id NOT IN ("
            "  SELECT entry_id FROM working_memory "
            "  WHERE task_id = ? AND scope = 'task' "
            "  ORDER BY created_at DESC, entry_id DESC LIMIT ?"
            ")",
            (task_id, task_id, max_entries_per_task),
        )
        # Drop vec rows for entries the prune above just removed.
        connection.execute(
            "DELETE FROM working_memory_vec "
            "WHERE memory_id NOT IN (SELECT entry_id FROM working_memory)"
        )

    return WorkingEntry(
        entry_id=entry_id,
        task_id=task_id,
        session_id=session_id,
        scope=scope,
        entry_type=entry_type,
        step_id=step_id,
        action_id=action_id,
        tool_id=tool_id,
        content=content,
        content_hash=content_hash,
        metadata=metadata or {},
        token_estimate=token_estimate,
        created_at=now,
    )


def get(database: Database, entry_id: str) -> WorkingEntry:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM working_memory WHERE entry_id = ?", (entry_id,)
        ).fetchone()
    if row is None:
        raise WorkingEntryNotFoundError(entry_id)
    return _from_row(row)


def lexical_rank(
    database: Database,
    match_query: str,
    limit: int,
    *,
    task_id: str,
    session_id: str | None,
) -> list[WorkingEntry]:
    if not match_query.strip():
        return []
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT wm.* FROM working_memory_fts fts "
            "JOIN working_memory wm ON wm.rowid = fts.rowid "
            f"WHERE fts.working_memory_fts MATCH ? AND {_SCOPE_FILTER} "
            "ORDER BY fts.rank LIMIT ?",
            (match_query, task_id, session_id, limit),
        ).fetchall()
    return [_from_row(row) for row in rows]


def vector_matches(
    database: Database,
    embedding: list[float],
    limit: int,
    *,
    task_id: str,
    session_id: str | None,
) -> list[VectorEntryMatch]:
    serialized = sqlite_vec.serialize_float32(embedding)
    with closing(database.connect()) as connection:
        vec_rows = connection.execute(
            "SELECT memory_id, distance FROM working_memory_vec "
            "WHERE embedding MATCH ? AND k = ? ORDER BY distance",
            (serialized, limit),
        ).fetchall()
        results: list[VectorEntryMatch] = []
        for vec_row in vec_rows:
            row = connection.execute(
                f"SELECT * FROM working_memory WHERE entry_id = ? AND {_SCOPE_FILTER}",
                (vec_row["memory_id"], task_id, session_id),
            ).fetchone()
            if row is not None:
                results.append(
                    VectorEntryMatch(entry=_from_row(row), distance=float(vec_row["distance"]))
                )
    return results


def recent(
    database: Database,
    *,
    task_id: str,
    session_id: str | None,
    limit: int,
) -> list[WorkingEntry]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM working_memory WHERE {_SCOPE_FILTER} "
            "ORDER BY created_at DESC LIMIT ?",
            (task_id, session_id, limit),
        ).fetchall()
    return [_from_row(row) for row in rows]


def write_embedding(
    database: Database,
    entry_id: str,
    embedding: list[float],
    *,
    dimension: int,
) -> bool:
    if len(embedding) != dimension:
        raise ValueError(f"embedding has dimension {len(embedding)}, expected {dimension}")
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT 1 FROM working_memory WHERE entry_id = ?", (entry_id,)
        ).fetchone()
        if row is None:
            return False
        connection.execute(
            "DELETE FROM working_memory_vec WHERE memory_id = ?", (entry_id,)
        )
        connection.execute(
            "INSERT INTO working_memory_vec (memory_id, embedding) VALUES (?, ?)",
            (entry_id, sqlite_vec.serialize_float32(embedding)),
        )
    return True


def escalate_scope(
    database: Database,
    entry_id: str,
    *,
    trace_id: str,
) -> WorkingEntry:
    """Promote a task-scoped entry to session scope so it outlives its task."""
    entry = get(database, entry_id)
    if entry.scope == "session":
        return entry
    if entry.session_id is None:
        raise ValueError("session-scoped entry requires a session")
    with transaction(database) as connection:
        connection.execute(
            "UPDATE working_memory SET scope = 'session' WHERE entry_id = ?",
            (entry_id,),
        )
    return get(database, entry_id)


def delete_older_than(
    database: Database,
    *,
    cutoff: str,
    limit: int = 1000,
) -> int:
    """Delete the oldest entries older than `cutoff`, up to `limit` rows.

    Plain `DELETE ... LIMIT` is not portable SQLite (it requires the
    SQLITE_ENABLE_UPDATE_DELETE_LIMIT build option), so the deletion set is
    selected by rowid subquery instead.
    """
    with transaction(database) as connection:
        cursor = connection.execute(
            "DELETE FROM working_memory WHERE rowid IN ("
            "  SELECT rowid FROM working_memory "
            "  WHERE created_at < ? ORDER BY created_at LIMIT ?"
            ")",
            (cutoff, limit),
        )
        # working_memory_vec has no created_at of its own; prune it against
        # what the delete above just left behind, same as write()'s prune.
        connection.execute(
            "DELETE FROM working_memory_vec "
            "WHERE memory_id NOT IN (SELECT entry_id FROM working_memory)"
        )
        return cursor.rowcount


def count_for_task(database: Database, task_id: str) -> int:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS n FROM working_memory WHERE task_id = ?", (task_id,)
        ).fetchone()
    return int(row["n"])
