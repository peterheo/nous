"""SQLite-backed background job queue operations."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from harness.ids import new_id, utc_now
from harness.store import events
from harness.store.db import Database, transaction


@dataclass(frozen=True, slots=True)
class Job:
    job_id: str
    kind: str
    payload: dict[str, Any]
    priority: int
    status: str
    attempts: int
    run_after: str | None
    created_at: str
    updated_at: str


def _from_row(row: sqlite3.Row) -> Job:
    return Job(
        job_id=row["job_id"],
        kind=row["kind"],
        payload=json.loads(row["payload"]),
        priority=row["priority"],
        status=row["status"],
        attempts=row["attempts"],
        run_after=row["run_after"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def enqueue_in_transaction(
    connection: sqlite3.Connection,
    *,
    kind: str,
    payload: dict[str, Any],
    priority: int = 2,
    run_after: str | None = None,
) -> str:
    job_id = new_id("job")
    now = utc_now()
    connection.execute(
        "INSERT INTO jobs "
        "(job_id, kind, payload, priority, status, run_after, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, 'queued', ?, ?, ?)",
        (
            job_id,
            kind,
            json.dumps(payload, separators=(",", ":"), sort_keys=True),
            priority,
            run_after,
            now,
            now,
        ),
    )
    return job_id


def enqueue(
    database: Database,
    *,
    kind: str,
    payload: dict[str, Any],
    priority: int = 2,
    run_after: str | None = None,
) -> str:
    with transaction(database) as connection:
        return enqueue_in_transaction(
            connection,
            kind=kind,
            payload=payload,
            priority=priority,
            run_after=run_after,
        )


def list_all(database: Database) -> list[Job]:
    with closing(database.connect()) as connection:
        rows = connection.execute("SELECT * FROM jobs ORDER BY created_at, job_id").fetchall()
    return [_from_row(row) for row in rows]


def schedule_maintenance(
    database: Database,
    *,
    recent_turn_budget: int,
    consolidation_trigger_sessions: int,
    lifecycle_enabled: bool = False,
    lifecycle_sweep_interval_s: int = 86_400,
) -> int:
    """Enqueue due summarize/consolidate/lifecycle work without creating duplicates."""
    scheduled = 0
    with transaction(database) as connection:
        if lifecycle_enabled:
            cutoff = (
                (datetime.now(UTC) - timedelta(seconds=lifecycle_sweep_interval_s))
                .isoformat()
                .replace("+00:00", "Z")
            )
            recent_sweep = connection.execute(
                "SELECT 1 FROM jobs WHERE kind = 'lifecycle_sweep' AND "
                "(status IN ('queued', 'running') OR updated_at > ?) LIMIT 1",
                (cutoff,),
            ).fetchone()
            if recent_sweep is None:
                enqueue_in_transaction(connection, kind="lifecycle_sweep", payload={})
                scheduled += 1
        active_rows = connection.execute(
            "SELECT kind, payload FROM jobs WHERE status IN ('queued', 'running') "
            "AND kind IN ('summarize', 'consolidate')"
        ).fetchall()
        active_summary_sessions: set[str] = set()
        consolidate_active = False
        for row in active_rows:
            payload = json.loads(row["payload"])
            if row["kind"] == "summarize" and payload.get("session_id") is not None:
                active_summary_sessions.add(str(payload["session_id"]))
            elif row["kind"] == "consolidate":
                consolidate_active = True

        session_rows = connection.execute("SELECT session_id FROM sessions").fetchall()
        for session_row in session_rows:
            session_id = session_row["session_id"]
            if session_id in active_summary_sessions:
                continue
            covered = connection.execute(
                "SELECT COALESCE(MAX(covers_seq_end), 0) FROM summaries WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
            unsummarized = connection.execute(
                "SELECT COALESCE(SUM(token_estimate), 0) FROM turns "
                "WHERE session_id = ? AND seq > ?",
                (session_id, covered),
            ).fetchone()[0]
            if unsummarized > recent_turn_budget:
                enqueue_in_transaction(
                    connection,
                    kind="summarize",
                    payload={"session_id": session_id},
                )
                scheduled += 1

        session_count = len(session_rows)
        prior_rows = connection.execute(
            "SELECT payload FROM jobs WHERE kind = 'consolidate' ORDER BY created_at DESC, "
            "job_id DESC LIMIT 1"
        ).fetchone()
        prior_count = (
            int(json.loads(prior_rows["payload"]).get("session_count", 0))
            if prior_rows is not None
            else 0
        )
        # Only a pending candidate NEWER than the served version blocks
        # another automatic consolidation; older candidates are stale.
        pending_core = connection.execute(
            "SELECT 1 FROM core_memory WHERE pending_review = 1 AND version > "
            "(SELECT COALESCE(MAX(version), 0) FROM core_memory WHERE pending_review = 0) "
            "LIMIT 1"
        ).fetchone()
        if (
            not consolidate_active
            and pending_core is None
            and session_count - prior_count >= consolidation_trigger_sessions
        ):
            enqueue_in_transaction(
                connection,
                kind="consolidate",
                payload={"session_count": session_count},
            )
            scheduled += 1
    return scheduled


def claim_next(database: Database, *, kinds: set[str]) -> Job | None:
    if not kinds:
        return None
    placeholders = ",".join("?" for _ in kinds)
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            f"SELECT * FROM jobs WHERE status = 'queued' "  # noqa: S608 - placeholders below
            f"AND kind IN ({placeholders}) AND (run_after IS NULL OR run_after <= ?) "
            # rowid breaks created_at ties in insertion order, so jobs
            # enqueued in one transaction are claimed in enqueue order.
            "ORDER BY priority, created_at, rowid LIMIT 1",
            (*sorted(kinds), now),
        ).fetchone()
        if row is None:
            return None
        connection.execute(
            "UPDATE jobs SET status = 'running', attempts = attempts + 1, updated_at = ? "
            "WHERE job_id = ?",
            (now, row["job_id"]),
        )
        claimed = connection.execute(
            "SELECT * FROM jobs WHERE job_id = ?", (row["job_id"],)
        ).fetchone()
    return _from_row(claimed)


def complete(database: Database, job_id: str) -> None:
    with transaction(database) as connection:
        connection.execute(
            "UPDATE jobs SET status = 'done', updated_at = ? WHERE job_id = ?",
            (utc_now(), job_id),
        )


def requeue_running(database: Database) -> int:
    """Recover jobs left running by a prior process interruption."""
    with transaction(database) as connection:
        cursor = connection.execute(
            "UPDATE jobs SET status = 'queued', updated_at = ? WHERE status = 'running'",
            (utc_now(),),
        )
    return cursor.rowcount


def release(database: Database, job_id: str) -> None:
    """Return an interrupted running job to the queue without another attempt."""
    with transaction(database) as connection:
        connection.execute(
            "UPDATE jobs SET status = 'queued', "
            "attempts = CASE WHEN attempts > 0 THEN attempts - 1 ELSE 0 END, updated_at = ? "
            "WHERE job_id = ? AND status = 'running'",
            (utc_now(), job_id),
        )


def fail(
    database: Database,
    job: Job,
    *,
    max_attempts: int,
    trace_id: str,
    session_id: str | None,
) -> None:
    status = "dead" if job.attempts >= max_attempts else "queued"
    now = utc_now()
    with transaction(database) as connection:
        connection.execute(
            "UPDATE jobs SET status = ?, updated_at = ? WHERE job_id = ?",
            (status, now, job.job_id),
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="job_dead" if status == "dead" else "job_failed",
            payload={"job_id": job.job_id, "kind": job.kind},
        )
