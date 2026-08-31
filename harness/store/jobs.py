"""SQLite-backed background job queue operations."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from harness.ids import new_id, utc_now
from harness.serialization import canonical_json
from harness.store import events
from harness.store.db import Database, transaction

_DONE_RETENTION_DAYS = 7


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
            canonical_json(payload),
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


def list_by_status(database: Database, status: str, *, limit: int = 50) -> list[Job]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM jobs WHERE status = ? ORDER BY updated_at DESC, job_id LIMIT ?",
            (status, limit),
        ).fetchall()
    return [_from_row(row) for row in rows]


def get(database: Database, job_id: str) -> Job | None:
    with closing(database.connect()) as connection:
        row = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
    return None if row is None else _from_row(row)


def status_counts(database: Database) -> dict[str, int]:
    """Queue depth by status, for /health and the jobs CLI."""
    with closing(database.connect()) as connection:
        rows = connection.execute("SELECT status, COUNT(*) AS count FROM jobs GROUP BY status")
        counted = {row["status"]: row["count"] for row in rows}
    return {status: counted.get(status, 0) for status in ("queued", "running", "done", "dead")}


def dead_needing_attention(database: Database) -> int:
    """Dead jobs an operator could still act on.

    A dead `agent_step` whose task has already reached a terminal status can
    accomplish nothing: the only remedy the system offers is `requeue`, and
    requeuing an iteration for a task the state machine has closed does no work.
    Counting it as a degradation makes `/health` report a condition nobody can
    clear — three such rows from 2026-08-01 and 2026-08-06 held the container
    unhealthy for 159 consecutive checks, which is long enough that the signal
    stopped distinguishing a new fault from the old ones.

    **Only `agent_step`.** Every other kind still counts even when its task is
    terminal, because their work outlives the task: a dead `extract` means the
    turn's memories were never written, and requeuing it does the extraction. An
    earlier version of this exemption keyed on the terminal task alone, and two
    dead `extract` rows for *completed* tasks — created when `llama-gen` was
    restarted mid-extraction on 2026-08-15 — were reported as healthy. Losing
    memory extraction is exactly what this signal exists to surface.

    A dead job whose payload names no task also still counts: the default is
    that a dead job needs a human.
    """
    # Imported here because `tasks` imports this module; the terminal set has
    # one owner and duplicating it here is how two allowlists start to drift.
    from harness.store.tasks import TERMINAL_STATUSES

    placeholders = ",".join("?" for _ in TERMINAL_STATUSES)
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS count FROM jobs WHERE status = 'dead' AND NOT ("
            "  kind = 'agent_step' AND EXISTS ("
            "    SELECT 1 FROM tasks WHERE tasks.task_id ="
            "      json_extract(jobs.payload, '$.task_id')"
            f"      AND tasks.status IN ({placeholders})))",
            tuple(sorted(TERMINAL_STATUSES)),
        ).fetchone()
    return int(row["count"])


def discard(database: Database, job_id: str) -> Job:
    """Operator act: drop a dead job that will never be requeued.

    The counterpart to `requeue`, and the reason a dead row was previously
    permanent: the queue offered no way to say "this one is finished with".
    Dead only — anything else still belongs to the worker.
    """
    with transaction(database) as connection:
        row = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise LookupError(job_id)
        if row["status"] != "dead":
            raise ValueError(f"job is {row['status']}, not dead")
        connection.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))
    return _from_row(row)


def requeue(database: Database, job_id: str) -> Job:
    """Operator act: put a dead job back on the queue with a fresh attempt count."""
    with transaction(database) as connection:
        row = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise LookupError(job_id)
        if row["status"] != "dead":
            raise ValueError(f"job is {row['status']}, not dead")
        connection.execute(
            "UPDATE jobs SET status = 'queued', attempts = 0, updated_at = ? WHERE job_id = ?",
            (utc_now(), job_id),
        )
        requeued = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
    return _from_row(requeued)


def _enqueue_periodic_in_transaction(
    connection: sqlite3.Connection, *, kind: str, interval_s: int
) -> int:
    """Enqueue a payload-free periodic job unless one is live or ran inside the interval.

    Returns how many were enqueued, so the caller's count is the sum of what
    each cadence did. The `queued`/`running` half is what keeps a slow job from
    being scheduled twice; the timestamp half is the cadence itself.
    """
    cutoff = (datetime.now(UTC) - timedelta(seconds=interval_s)).isoformat().replace("+00:00", "Z")
    recent = connection.execute(
        "SELECT 1 FROM jobs WHERE kind = ? AND "
        "(status IN ('queued', 'running') OR updated_at > ?) LIMIT 1",
        (kind, cutoff),
    ).fetchone()
    if recent is not None:
        return 0
    enqueue_in_transaction(connection, kind=kind, payload={})
    return 1


def schedule_maintenance(
    database: Database,
    *,
    recent_turn_budget: int,
    consolidation_trigger_sessions: int,
    lifecycle_enabled: bool = False,
    lifecycle_sweep_interval_s: int = 86_400,
    reflection_enabled: bool = False,
    posture_computation_interval_s: int = 604_800,
    working_memory_enabled: bool = False,
    working_memory_sweep_interval_s: int = 86_400,
) -> int:
    """Enqueue due summarize/consolidate/lifecycle/posture/working-memory work without duplicates."""
    scheduled = 0
    with transaction(database) as connection:
        _prune_completed_in_transaction(
            connection, older_than_days=_DONE_RETENTION_DAYS, limit=1_000
        )
        if lifecycle_enabled:
            scheduled += _enqueue_periodic_in_transaction(
                connection, kind="lifecycle_sweep", interval_s=lifecycle_sweep_interval_s
            )
        if reflection_enabled:
            scheduled += _enqueue_periodic_in_transaction(
                connection,
                kind="posture_computation",
                interval_s=posture_computation_interval_s,
            )
        if working_memory_enabled:
            scheduled += _enqueue_periodic_in_transaction(
                connection,
                kind="working_memory_sweep",
                interval_s=working_memory_sweep_interval_s,
            )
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

        # One grouped query instead of two per session: only sessions carrying
        # turns past their last summary can be due, and the sum is computed
        # inside the same scan. The old N+1 loop ran over every session ever
        # created, on every idle poll tick, holding a write lock.
        due_rows = connection.execute(
            "SELECT turns.session_id AS session_id FROM turns "
            "LEFT JOIN (SELECT session_id, MAX(covers_seq_end) AS covered "
            "           FROM summaries GROUP BY session_id) AS s "
            "  ON s.session_id = turns.session_id "
            "WHERE turns.seq > COALESCE(s.covered, 0) "
            "GROUP BY turns.session_id "
            "HAVING SUM(turns.token_estimate) > ? "
            "ORDER BY turns.session_id",
            (recent_turn_budget,),
        ).fetchall()
        for due_row in due_rows:
            session_id = due_row["session_id"]
            if session_id in active_summary_sessions:
                continue
            enqueue_in_transaction(
                connection,
                kind="summarize",
                payload={"session_id": session_id},
            )
            scheduled += 1

        session_count = connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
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


def _prune_completed_in_transaction(
    connection: sqlite3.Connection, *, older_than_days: int, limit: int
) -> int:
    """Delete one bounded batch of old completed jobs on an open transaction.

    The latest consolidation payload is retained because maintenance uses its
    session count as scheduling state.

    Connection-taking rather than `Database`-taking because `schedule_maintenance`
    prunes as part of its own transaction, and `transaction()` opens a fresh
    connection under `BEGIN IMMEDIATE` — calling the wrapper from inside one
    would block on the write lock it already holds. Both callers shared this
    statement by copy until 2026-08-19.
    """
    if older_than_days < 0 or limit <= 0:
        raise ValueError("invalid completed-job retention")
    cutoff = (
        (datetime.now(UTC) - timedelta(days=older_than_days)).isoformat().replace("+00:00", "Z")
    )
    cursor = connection.execute(
        "DELETE FROM jobs WHERE job_id IN ("
        "SELECT job_id FROM jobs WHERE status = 'done' AND updated_at < ? "
        "AND job_id != COALESCE(("
        "  SELECT job_id FROM jobs WHERE kind = 'consolidate' "
        "  ORDER BY created_at DESC, job_id DESC LIMIT 1"
        "), '') ORDER BY updated_at, job_id LIMIT ?)",
        (cutoff, limit),
    )
    return cursor.rowcount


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
    error: Mapping[str, str] | None = None,
    retry_backoff_s: float = 0.0,
) -> None:
    """Record a failed attempt; ``error`` carries already-redacted detail.

    Callers build ``error`` with ``diagnostics.describe_error`` so the recorded
    message is bounded and secret-free before it reaches the event payload.

    ``retry_backoff_s`` spaces the retry: the requeued job is deferred by
    ``retry_backoff_s * 2 ** (attempts - 1)``. Without it every attempt landed
    on the next 250 ms poll, so all of them fell inside whatever outage caused
    the first — `task_a86c2e43` (2026-08-06) reached a llama.cpp server 20 s
    into a 32 s cold start and was dead 1.5 s later, both attempts spent on the
    503s the load window was always going to return. A dead job is never
    deferred: nothing will claim it again, so a `run_after` would only mislead
    an operator reading the queue.
    """
    status = "dead" if job.attempts >= max_attempts else "queued"
    now = utc_now()
    run_after = None
    if status == "queued" and retry_backoff_s > 0:
        delay = retry_backoff_s * 2 ** max(job.attempts - 1, 0)
        run_after = (
            (datetime.now(UTC) + timedelta(seconds=delay)).isoformat().replace("+00:00", "Z")
        )
    payload: dict[str, Any] = {"job_id": job.job_id, "kind": job.kind}
    if error:
        payload.update(error)
    with transaction(database) as connection:
        connection.execute(
            "UPDATE jobs SET status = ?, run_after = ?, updated_at = ? WHERE job_id = ?",
            (status, run_after, now, job.job_id),
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="job_dead" if status == "dead" else "job_failed",
            payload=payload,
        )
