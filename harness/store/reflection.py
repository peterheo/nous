"""Phase 12 governance watches and the draft inventory.

Two tables, one rule between them: nothing written here confers authority. A
watch row is a transcription of a threshold the operator already ratified
elsewhere, and this module evaluates and stamps it but never edits `reference`
or `threshold` — the machine's whole contribution is a timestamp and an event.

`crossed_at` is write-once. `record_crossing` refuses a second write rather
than overwriting, because a crossing is a fact awaiting §7.1 by hand and a
re-armed watch would silently reset the human's queue. Only `ack_crossing`
touches the row afterwards.

Draft rows carry status and a workspace path, never content. Composition and
rejection both land as rows so the inventory shows what was refused as well as
what awaits reading; the file itself is written by `harness.reflection.verify`
only after the row and its `draft_composed` event have committed (§5.1).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass

from harness.ids import new_id, utc_now
from harness.store import events
from harness.store.db import Database, transaction

InjectionHook = Callable[[sqlite3.Connection], None]

WATCH_KINDS = ("ledger_trigger", "risk_review", "posture")
DRAFT_KINDS = ("evidence_memo", "risk_note")
DRAFT_STATUSES = ("composed", "rejected", "withdrawn")
OPEN_DRAFT_STATUS = "composed"
WITHDRAWN_DRAFT_STATUS = "withdrawn"


@dataclass(frozen=True, slots=True)
class GovernanceWatch:
    watch_id: str
    kind: str
    reference: str
    threshold: str
    last_evaluated_at: str | None
    crossed_at: str | None
    acked_at: str | None


@dataclass(frozen=True, slots=True)
class GovernanceDraft:
    draft_id: str
    kind: str
    watch_id: str | None
    workspace_path: str
    status: str
    created_at: str


def _watch(row: sqlite3.Row) -> GovernanceWatch:
    return GovernanceWatch(**dict(row))


def _draft(row: sqlite3.Row) -> GovernanceDraft:
    return GovernanceDraft(**dict(row))


def create_watch(
    database: Database,
    *,
    kind: str,
    reference: str,
    threshold: str,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> GovernanceWatch:
    """Register one transcribed threshold. Lands unevaluated and uncrossed."""
    if kind not in WATCH_KINDS:
        raise ValueError(f"unknown watch kind: {kind}")
    if not reference.strip():
        raise ValueError("watch reference must not be empty")
    if not threshold.strip():
        raise ValueError("watch threshold must not be empty")
    watch_id = new_id("watch")
    with transaction(database) as connection:
        connection.execute(
            "INSERT INTO governance_watches (watch_id, kind, reference, threshold, "
            "last_evaluated_at, crossed_at, acked_at) VALUES (?, ?, ?, ?, NULL, NULL, NULL)",
            (watch_id, kind, reference, threshold),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="watch_registered",
            payload={"watch_id": watch_id, "kind": kind, "reference": reference},
        )
    return GovernanceWatch(
        watch_id=watch_id,
        kind=kind,
        reference=reference,
        threshold=threshold,
        last_evaluated_at=None,
        crossed_at=None,
        acked_at=None,
    )


def get_watch(database: Database, watch_id: str) -> GovernanceWatch:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM governance_watches WHERE watch_id = ?", (watch_id,)
        ).fetchone()
    if row is None:
        raise LookupError(watch_id)
    return _watch(row)


def list_watches(database: Database, *, kind: str | None = None) -> list[GovernanceWatch]:
    if kind is not None and kind not in WATCH_KINDS:
        raise ValueError(f"unknown watch kind: {kind}")
    where = " WHERE kind = ?" if kind is not None else ""
    parameters = (kind,) if kind is not None else ()
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM governance_watches{where} ORDER BY kind, reference, watch_id",
            parameters,
        ).fetchall()
    return [_watch(row) for row in rows]


def record_evaluation(database: Database, watch_id: str, *, trace_id: str) -> GovernanceWatch:
    """Stamp that the watch was checked. Deliberately eventless.

    Evaluation runs on cadence and produces no fact; only a crossing does, and
    an event per check would bury `watch_crossed` in its own noise. `trace_id`
    is accepted so the call site is uniform with the writes that do emit one.
    """
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT watch_id FROM governance_watches WHERE watch_id = ?", (watch_id,)
        ).fetchone()
        if row is None:
            raise LookupError(watch_id)
        connection.execute(
            "UPDATE governance_watches SET last_evaluated_at = ? WHERE watch_id = ?",
            (now, watch_id),
        )
    return get_watch(database, watch_id)


def record_crossing(
    database: Database,
    watch_id: str,
    *,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> GovernanceWatch:
    """Stamp `crossed_at` and its event in one transaction (§5.1).

    Write-once: a watch already crossed raises rather than re-stamping. The
    evaluation timestamp moves with it, so the crossing and the check that
    found it never disagree.
    """
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM governance_watches WHERE watch_id = ?", (watch_id,)
        ).fetchone()
        if row is None:
            raise LookupError(watch_id)
        if row["crossed_at"] is not None:
            raise ValueError(f"watch already crossed: {watch_id}")
        connection.execute(
            "UPDATE governance_watches SET crossed_at = ?, last_evaluated_at = ? "
            "WHERE watch_id = ?",
            (now, now, watch_id),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="watch_crossed",
            payload={
                "watch_id": watch_id,
                "kind": row["kind"],
                "reference": row["reference"],
            },
        )
    return get_watch(database, watch_id)


def ack_crossing(
    database: Database,
    watch_id: str,
    *,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> GovernanceWatch:
    """Record that the operator has seen a crossing. The only write after one."""
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM governance_watches WHERE watch_id = ?", (watch_id,)
        ).fetchone()
        if row is None:
            raise LookupError(watch_id)
        if row["crossed_at"] is None:
            raise ValueError(f"watch has not crossed: {watch_id}")
        connection.execute(
            "UPDATE governance_watches SET acked_at = ? WHERE watch_id = ?", (now, watch_id)
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="watch_acked",
            payload={
                "watch_id": watch_id,
                "kind": row["kind"],
                "reference": row["reference"],
            },
        )
    return get_watch(database, watch_id)


def record_draft(
    database: Database,
    *,
    kind: str,
    watch_id: str | None = None,
    workspace_path: str,
    status: str,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> GovernanceDraft:
    """Record one composition attempt, accepted or refused.

    `after_change` is where the caller's own verification bookkeeping joins the
    same transaction as the event, so acceptance is atomic per §5.1.
    """
    if kind not in DRAFT_KINDS:
        raise ValueError(f"unknown draft kind: {kind}")
    if status not in (OPEN_DRAFT_STATUS, "rejected"):
        raise ValueError(f"a draft may only be recorded as composed or rejected: {status}")
    if not workspace_path.strip():
        raise ValueError("draft workspace_path must not be empty")
    draft_id = new_id("draft")
    now = utc_now()
    with transaction(database) as connection:
        if watch_id is not None:
            watch = connection.execute(
                "SELECT watch_id FROM governance_watches WHERE watch_id = ?", (watch_id,)
            ).fetchone()
            if watch is None:
                raise LookupError(watch_id)
        connection.execute(
            "INSERT INTO governance_drafts (draft_id, kind, watch_id, workspace_path, "
            "status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (draft_id, kind, watch_id, workspace_path, status, now),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type=("draft_composed" if status == OPEN_DRAFT_STATUS else "draft_rejected"),
            payload={
                "draft_id": draft_id,
                "kind": kind,
                "watch_id": watch_id,
                "workspace_path": workspace_path,
            },
        )
    return GovernanceDraft(
        draft_id=draft_id,
        kind=kind,
        watch_id=watch_id,
        workspace_path=workspace_path,
        status=status,
        created_at=now,
    )


def get_draft(database: Database, draft_id: str) -> GovernanceDraft:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM governance_drafts WHERE draft_id = ?", (draft_id,)
        ).fetchone()
    if row is None:
        raise LookupError(draft_id)
    return _draft(row)


def withdraw_draft(database: Database, draft_id: str, *, trace_id: str) -> GovernanceDraft:
    """Retire a composed draft from the inventory. The file is the operator's."""
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM governance_drafts WHERE draft_id = ?", (draft_id,)
        ).fetchone()
        if row is None:
            raise LookupError(draft_id)
        if row["status"] != OPEN_DRAFT_STATUS:
            raise ValueError(f"only a composed draft may be withdrawn: {row['status']}")
        connection.execute(
            "UPDATE governance_drafts SET status = ? WHERE draft_id = ?",
            (WITHDRAWN_DRAFT_STATUS, draft_id),
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="draft_withdrawn",
            payload={
                "draft_id": draft_id,
                "kind": row["kind"],
                "workspace_path": row["workspace_path"],
            },
        )
    return get_draft(database, draft_id)


def list_drafts(database: Database, *, status: str | None = None) -> list[GovernanceDraft]:
    """Newest first, because the inventory is read from the top."""
    if status is not None and status not in DRAFT_STATUSES:
        raise ValueError(f"unknown draft status: {status}")
    where = " WHERE status = ?" if status is not None else ""
    parameters = (status,) if status is not None else ()
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM governance_drafts{where} ORDER BY created_at DESC, draft_id DESC",
            parameters,
        ).fetchall()
    return [_draft(row) for row in rows]


def unresolved_record_ids(database: Database, record_ids: Sequence[str]) -> list[str]:
    """Return the cited ids matching no `events` and no `memories` row, in order.

    The citation checker lives in `harness.reflection.verify`, but the lookup
    lives here: every SQLite read in the harness goes through this package, and
    a verifier holding its own cursor would be the second path.
    """
    if not record_ids:
        return []
    unresolved: list[str] = []
    with closing(database.connect()) as connection:
        for record_id in record_ids:
            row = connection.execute(
                "SELECT 1 FROM events WHERE event_id = ? "
                "UNION ALL SELECT 1 FROM memories WHERE memory_id = ? LIMIT 1",
                (record_id, record_id),
            ).fetchone()
            if row is None:
                unresolved.append(record_id)
    return unresolved


def open_draft_count(database: Database) -> int:
    """How many composed drafts await the operator — the `max_open_drafts` bound."""
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS count FROM governance_drafts WHERE status = ?",
            (OPEN_DRAFT_STATUS,),
        ).fetchone()
    return int(row["count"])
