"""Session persistence and the atomic conversational turn commit."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from harness.config import estimate_tokens
from harness.ids import new_id, utc_now
from harness.store import events, jobs
from harness.store.db import Database, transaction

InjectionHook = Callable[[sqlite3.Connection], None]


class SessionNotFound(LookupError):  # noqa: N818 - concise public domain exception
    pass


class VersionConflict(RuntimeError):  # noqa: N818 - term used by the build specification
    def __init__(self, session_id: str) -> None:
        super().__init__(f"session version changed during commit: {session_id}")


@dataclass(frozen=True, slots=True)
class Session:
    session_id: str
    active_goal: str | None
    turn_count: int
    latest_committed_turn_id: str | None
    summary_version: int
    core_memory_version: int
    open_questions: list[Any]
    created_at: str
    last_active_at: str
    version: int
    partition: str = "personal"


@dataclass(frozen=True, slots=True)
class SessionListing:
    """One row of session discovery. ``updated_at`` is the session's
    ``last_active_at`` under the field name MOBILE §5.2 gives the client."""

    session_id: str
    created_at: str
    updated_at: str
    title: str


@dataclass(frozen=True, slots=True)
class Turn:
    turn_id: str
    session_id: str
    seq: int
    role: str
    content: str
    token_estimate: int
    created_at: str


@dataclass(frozen=True, slots=True)
class TurnCommit:
    user_turn: Turn
    assistant_turn: Turn
    session: Session
    event_id: str
    job_id: str


def _session_from_row(row: sqlite3.Row) -> Session:
    return Session(
        session_id=row["session_id"],
        active_goal=row["active_goal"],
        turn_count=row["turn_count"],
        latest_committed_turn_id=row["latest_committed_turn_id"],
        summary_version=row["summary_version"],
        core_memory_version=row["core_memory_version"],
        open_questions=json.loads(row["open_questions"]),
        created_at=row["created_at"],
        last_active_at=row["last_active_at"],
        version=row["version"],
        partition=row["partition"],
    )


def _turn_from_row(row: sqlite3.Row) -> Turn:
    return Turn(**dict(row))


PARTITIONS = ("personal", "work")

# §5.2: a derived title is a list label, not a transcript.
TITLE_MAX_CHARS = 80


def create(
    database: Database, *, active_goal: str | None = None, partition: str = "personal"
) -> Session:
    if partition not in PARTITIONS:
        raise ValueError(f"unknown partition: {partition}")
    session_id = new_id("sess")
    now = utc_now()
    with transaction(database) as connection:
        connection.execute(
            "INSERT INTO sessions "
            "(session_id, active_goal, created_at, last_active_at, partition) "
            "VALUES (?, ?, ?, ?, ?)",
            (session_id, active_goal, now, now, partition),
        )
    return get(database, session_id)


def set_partition(database: Database, session_id: str, partition: str, *, trace_id: str) -> Session:
    """Set one session's partition context (BUILD_SPEC_PHASE8 §6.4).

    The only writer of session partition context. Its callers are the operator
    API and CLI alone — never model output, retrieved memory, or a tool
    observation (§9).
    """
    if partition not in PARTITIONS:
        raise ValueError(f"unknown partition: {partition}")
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT partition FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise SessionNotFound(session_id)
        connection.execute(
            "UPDATE sessions SET partition = ?, "
            "version = version + CASE WHEN partition != ? THEN 1 ELSE 0 END "
            "WHERE session_id = ?",
            (partition, partition, session_id),
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="session_partition_set",
            payload={"partition": partition, "previous_partition": row["partition"]},
        )
    return get(database, session_id)


def partition_of(database: Database, session_id: str | None) -> str:
    """The active partition context for a session, or the conservative default."""
    if session_id is None:
        return "personal"
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT partition FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    return row["partition"] if row is not None else "personal"


def get(database: Database, session_id: str) -> Session:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    if row is None:
        raise SessionNotFound(session_id)
    return _session_from_row(row)


def most_recent(database: Database, *, partition: str = "personal") -> Session | None:
    """The conversation to resume: the one last spoken in, within one partition.

    Ordered by `last_active_at` rather than `created_at` so an abandoned shell
    opened after a real conversation does not become the thing "last time"
    refers to. Partition-scoped because resuming is a context-widening act and
    Phase 8 §6.4 keeps partitions apart.
    """
    if partition not in PARTITIONS:
        raise ValueError(f"unknown partition: {partition}")
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM sessions WHERE partition = ? "
            "ORDER BY last_active_at DESC, session_id DESC LIMIT 1",
            (partition,),
        ).fetchone()
    return None if row is None else _session_from_row(row)


def recent(
    database: Database, *, limit: int = 20, partition: str = "personal"
) -> list[SessionListing]:
    """Sessions to choose between, newest activity first (MOBILE §5.2).

    Ordered like ``most_recent`` and scoped like it: one partition, because a
    title is conversation content and Phase 8 §6.4 makes crossing a partition
    an operator act. The title is derived, never stored — the latest summary
    if the session has one, otherwise its opening user turn, otherwise
    nothing at all for a session that was opened and never spoken in.
    """
    if partition not in PARTITIONS:
        raise ValueError(f"unknown partition: {partition}")
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT s.session_id, s.created_at, s.last_active_at, "
            "  (SELECT content FROM summaries WHERE session_id = s.session_id "
            "    ORDER BY covers_seq_end DESC, created_at DESC LIMIT 1) AS summary, "
            "  (SELECT content FROM turns WHERE session_id = s.session_id "
            "    AND role = 'user' ORDER BY seq LIMIT 1) AS opening "
            "FROM sessions s WHERE s.partition = ? "
            "ORDER BY s.last_active_at DESC, s.session_id DESC LIMIT ?",
            (partition, limit),
        ).fetchall()
    return [
        SessionListing(
            session_id=row["session_id"],
            created_at=row["created_at"],
            updated_at=row["last_active_at"],
            title=row["summary"] or (row["opening"] or "")[:TITLE_MAX_CHARS],
        )
        for row in rows
    ]


def list_turns(database: Database, session_id: str) -> list[Turn]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM turns WHERE session_id = ? ORDER BY seq", (session_id,)
        ).fetchall()
    return [_turn_from_row(row) for row in rows]


def load_with_turns(database: Database, session_id: str) -> tuple[Session, list[Turn]]:
    """Load a session and its turn snapshot in one read transaction."""
    with closing(database.connect()) as connection:
        connection.execute("BEGIN")
        try:
            session_row = connection.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if session_row is None:
                raise SessionNotFound(session_id)
            turn_rows = connection.execute(
                "SELECT * FROM turns WHERE session_id = ? ORDER BY seq", (session_id,)
            ).fetchall()
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
    return _session_from_row(session_row), [_turn_from_row(row) for row in turn_rows]


def get_turn_pair(
    database: Database,
    *,
    session_id: str,
    user_turn_id: str,
    assistant_turn_id: str,
) -> tuple[Turn, Turn]:
    """Load and validate one committed user/assistant turn pair."""
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM turns WHERE session_id = ? AND turn_id IN (?, ?) ORDER BY seq",
            (session_id, user_turn_id, assistant_turn_id),
        ).fetchall()
    if len(rows) != 2:
        raise LookupError("committed turn pair not found")
    user, assistant = (_turn_from_row(row) for row in rows)
    if (
        user.turn_id != user_turn_id
        or user.role != "user"
        or assistant.turn_id != assistant_turn_id
        or assistant.role != "assistant"
        or assistant.seq != user.seq + 1
    ):
        raise ValueError("turn IDs do not form a committed pair")
    return user, assistant


def list_jobs(database: Database) -> list[dict[str, Any]]:
    with closing(database.connect()) as connection:
        rows = connection.execute("SELECT * FROM jobs ORDER BY created_at, job_id").fetchall()
    return [dict(row) for row in rows]


def _insert_turn(
    connection: sqlite3.Connection,
    *,
    turn_id: str,
    session_id: str,
    seq: int,
    role: str,
    content: str,
    created_at: str,
) -> Turn:
    turn = Turn(
        turn_id=turn_id,
        session_id=session_id,
        seq=seq,
        role=role,
        content=content,
        token_estimate=estimate_tokens(content),
        created_at=created_at,
    )
    connection.execute(
        "INSERT INTO turns "
        "(turn_id, session_id, seq, role, content, token_estimate, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            turn.turn_id,
            turn.session_id,
            turn.seq,
            turn.role,
            turn.content,
            turn.token_estimate,
            turn.created_at,
        ),
    )
    return turn


def _commit_turn_once(
    database: Database,
    *,
    session_id: str,
    expected_version: int,
    user_content: str,
    assistant_content: str,
    trace_id: str,
    after_turn_inserts: InjectionHook | None,
    injected_memory_ids: list[str] | None,
) -> TurnCommit:
    now = utc_now()
    user_turn_id = new_id("turn")
    assistant_turn_id = new_id("turn")

    with transaction(database) as connection:
        session_row = connection.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if session_row is None:
            raise SessionNotFound(session_id)

        next_seq = session_row["turn_count"] * 2 + 1
        user_turn = _insert_turn(
            connection,
            turn_id=user_turn_id,
            session_id=session_id,
            seq=next_seq,
            role="user",
            content=user_content,
            created_at=now,
        )
        assistant_turn = _insert_turn(
            connection,
            turn_id=assistant_turn_id,
            session_id=session_id,
            seq=next_seq + 1,
            role="assistant",
            content=assistant_content,
            created_at=now,
        )

        if after_turn_inserts is not None:
            after_turn_inserts(connection)

        updated = connection.execute(
            "UPDATE sessions SET turn_count = turn_count + 1, "
            "latest_committed_turn_id = ?, last_active_at = ?, version = version + 1 "
            "WHERE session_id = ? AND version = ?",
            (assistant_turn_id, now, session_id, expected_version),
        )
        if updated.rowcount != 1:
            raise VersionConflict(session_id)

        payload: dict[str, Any] = {
            "assistant_turn_id": assistant_turn_id,
            "user_turn_id": user_turn_id,
        }
        if injected_memory_ids:
            # IDs only, in injection rank order — the gate-2 review tooling
            # reads these; memory content never enters the event log here.
            payload["injected_memory_ids"] = list(injected_memory_ids)
        event = events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="turn_committed",
            payload=payload,
        )
        job_id = jobs.enqueue_in_transaction(
            connection,
            kind="extract",
            payload={
                "assistant_turn_id": assistant_turn_id,
                "source_kind": "chat_turn",
                "session_id": session_id,
                "source_event_id": event.event_id,
                "trace_id": trace_id,
                "user_turn_id": user_turn_id,
            },
        )
        new_session_row = connection.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if new_session_row is None:  # pragma: no cover - protected by the transaction
            raise SessionNotFound(session_id)

    return TurnCommit(
        user_turn=user_turn,
        assistant_turn=assistant_turn,
        session=_session_from_row(new_session_row),
        event_id=event.event_id,
        job_id=job_id,
    )


def commit_turn(
    database: Database,
    *,
    session_id: str,
    expected_version: int,
    user_content: str,
    assistant_content: str,
    trace_id: str,
    after_turn_inserts: InjectionHook | None = None,
    injected_memory_ids: list[str] | None = None,
) -> TurnCommit:
    """Commit a generated turn pair only against the transcript version it observed.

    Retrying only this write would append an assistant response after turns that
    were not present when the response was generated. Callers may retry the
    complete load/retrieve/generate/commit operation instead.
    """
    return _commit_turn_once(
        database,
        session_id=session_id,
        expected_version=expected_version,
        user_content=user_content,
        assistant_content=assistant_content,
        trace_id=trace_id,
        after_turn_inserts=after_turn_inserts,
        injected_memory_ids=injected_memory_ids,
    )
