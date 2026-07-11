"""Session-summary persistence and overflow-span selection."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass

from harness.ids import new_id, utc_now
from harness.store import events
from harness.store.db import Database, transaction
from harness.store.sessions import Turn


@dataclass(frozen=True, slots=True)
class Summary:
    summary_id: str
    session_id: str
    covers_seq_start: int
    covers_seq_end: int
    content: str
    created_at: str


def _from_row(row: sqlite3.Row) -> Summary:
    return Summary(**dict(row))


def latest(database: Database, session_id: str) -> Summary | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM summaries WHERE session_id = ? "
            "ORDER BY covers_seq_end DESC, created_at DESC LIMIT 1",
            (session_id,),
        ).fetchone()
    return _from_row(row) if row is not None else None


def overflow_span(database: Database, session_id: str, recent_budget: int) -> list[Turn]:
    """Return the oldest complete turn pairs that no longer fit the recent window."""
    previous = latest(database, session_id)
    start = previous.covers_seq_end + 1 if previous else 1
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM turns WHERE session_id = ? AND seq >= ? ORDER BY seq",
            (session_id, start),
        ).fetchall()
    turns = [Turn(**dict(row)) for row in rows]
    total = sum(turn.token_estimate for turn in turns)
    if total <= recent_budget:
        return []
    overflow: list[Turn] = []
    index = 0
    while index + 1 < len(turns) and total > recent_budget:
        pair = turns[index : index + 2]
        overflow.extend(pair)
        total -= sum(turn.token_estimate for turn in pair)
        index += 2
    return overflow


def insert(
    database: Database,
    *,
    session_id: str,
    turns: list[Turn],
    content: str,
    trace_id: str,
) -> Summary:
    if not turns:
        raise ValueError("summary must cover at least one turn")
    summary_id = new_id("sum")
    now = utc_now()
    with transaction(database) as connection:
        connection.execute(
            "INSERT INTO summaries(summary_id, session_id, covers_seq_start, covers_seq_end, "
            "content, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (summary_id, session_id, turns[0].seq, turns[-1].seq, content, now),
        )
        connection.execute(
            "UPDATE sessions SET summary_version = summary_version + 1 WHERE session_id = ?",
            (session_id,),
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="summary_written",
            payload={
                "summary_id": summary_id,
                "covers_seq_start": turns[0].seq,
                "covers_seq_end": turns[-1].seq,
            },
        )
    return Summary(summary_id, session_id, turns[0].seq, turns[-1].seq, content, now)
