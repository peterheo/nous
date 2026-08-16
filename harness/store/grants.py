"""Corrections evidence, standing grants, and the budgeted standing path.

Corrections are the durable, attributable signal the trust ledger subtracts
(BUILD_SPEC_PHASE9 §1, §6.2). They are append-only: nothing in the harness
edits or deletes a correction, because the ledger's honesty depends on the
record not being revisable.

M36 adds the writer `standing_grants` shipped without: creation, exact-shape
matching at dispatch, daily budgets, and forfeiture. Three properties hold
throughout and are worth stating once rather than repeating at each call site.

*The standing path can only ever remove a confirmation, never add authority.*
`resolve` is consulted only for a dispatch that already requires confirmation,
and its single effect is to clear that flag. Every other gate — disclosure,
receipts, secrets scanning, caps, the gateway's own admission checks — runs
byte-identically on both paths (§0.1).

*Budgets are counted, not decremented.* `grant_usage` rows are the ledger;
`COUNT(*)` for the UTC day is the spend. There is no stored counter to drift
out of step with reality and no compensating write after a crash.

*Nothing here is reachable from a tool-execution context or names grant state
in anything the model can read* (§6.5). Event payloads carry ids, hashes, and
counts — never argument values.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from harness.grants import shapes
from harness.ids import new_id, utc_now
from harness.store import events
from harness.store.db import Database, transaction

InjectionHook = Callable[[sqlite3.Connection], None]
CORRECTION_KINDS = ("undo", "edit", "flag", "revoke_context")
# §6.6 forfeiture triggers, in the audited spelling used by `suspended_reason`.
SUSPENSION_REASONS = (
    "correction",
    "operator",
    "mcp_drift",
    "server_disabled",
    "consecutive_failures",
)
CONSECUTIVE_FAILURE_LIMIT = 3


@dataclass(frozen=True, slots=True)
class Correction:
    correction_id: str
    action_id: str
    kind: str
    created_at: str


@dataclass(frozen=True, slots=True)
class StandingGrant:
    grant_id: str
    tool_id: str
    shape: dict
    shape_sha256: str
    daily_budget: int
    status: str
    evidence_snapshot: dict
    granted_at: str
    suspended_reason: str | None


def _correction(row: sqlite3.Row) -> Correction:
    return Correction(
        correction_id=row["correction_id"],
        action_id=row["action_id"],
        kind=row["kind"],
        created_at=row["created_at"],
    )


def record_correction(
    database: Database,
    *,
    action_id: str,
    kind: str,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> Correction:
    """Record one correction and its audit event in a single transaction.

    The event payload carries ids and the tool, never argument values: a
    correction is evidence about a dispatch, not a copy of it.
    """
    with transaction(database) as connection:
        return record_correction_in_transaction(
            connection,
            action_id=action_id,
            kind=kind,
            trace_id=trace_id,
            after_change=after_change,
        )


def record_correction_in_transaction(
    connection: sqlite3.Connection,
    *,
    action_id: str,
    kind: str,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> Correction:
    """Record a correction inside the caller's transaction.

    Split out so escalating a feedback row can commit the correction, the
    forfeiture it triggers, and the link back to that row together. §5.1 makes
    the first two atomic; composing rather than nesting a second transaction is
    what keeps them that way.
    """
    if kind not in CORRECTION_KINDS:
        raise ValueError(f"unknown correction kind: {kind}")
    correction_id = new_id("corr")
    now = utc_now()
    action = connection.execute(
        "SELECT task_id, tool_id FROM actions WHERE action_id = ?", (action_id,)
    ).fetchone()
    if action is None:
        raise LookupError(action_id)
    connection.execute(
        "INSERT INTO corrections (correction_id, action_id, kind, created_at) VALUES (?, ?, ?, ?)",
        (correction_id, action_id, kind, now),
    )
    # §6.6: a correction attributed to an action that ran under a grant forfeits
    # that grant in the same transaction as the correction. The link is the
    # usage row, so this fires for exactly the actions the grant authorized —
    # never for a merely similar one someone confirmed.
    matched = connection.execute(
        "SELECT g.* FROM grant_usage u JOIN standing_grants g USING (grant_id) "
        "WHERE u.action_id = ? AND g.status = 'active'",
        (action_id,),
    ).fetchone()
    if matched is not None:
        _suspend(
            connection,
            matched,
            reason="correction",
            trace_id=trace_id,
            task_id=action["task_id"],
        )
    if after_change is not None:
        after_change(connection)
    events.append(
        connection,
        trace_id=trace_id,
        event_type="correction_recorded",
        task_id=action["task_id"],
        payload={
            "action_id": action_id,
            "tool_id": action["tool_id"],
            "kind": kind,
            "correction_id": correction_id,
        },
    )
    return Correction(correction_id=correction_id, action_id=action_id, kind=kind, created_at=now)


def list_corrections(database: Database, *, action_id: str | None = None) -> list[Correction]:
    with closing(database.connect()) as connection:
        if action_id is None:
            rows = connection.execute(
                "SELECT * FROM corrections ORDER BY created_at, correction_id"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM corrections WHERE action_id = ? ORDER BY created_at, correction_id",
                (action_id,),
            ).fetchall()
    return [_correction(row) for row in rows]


def _grant(row: sqlite3.Row) -> StandingGrant:
    return StandingGrant(
        grant_id=row["grant_id"],
        tool_id=row["tool_id"],
        shape=json.loads(row["shape"]),
        shape_sha256=row["shape_sha256"],
        daily_budget=row["daily_budget"],
        status=row["status"],
        evidence_snapshot=json.loads(row["evidence_snapshot"]),
        granted_at=row["granted_at"],
        suspended_reason=row["suspended_reason"],
    )


def list_grants(database: Database, *, status: str | None = None) -> list[StandingGrant]:
    """Return standing grants, newest last."""
    with closing(database.connect()) as connection:
        if status is None:
            rows = connection.execute(
                "SELECT * FROM standing_grants ORDER BY granted_at, grant_id"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM standing_grants WHERE status = ? ORDER BY granted_at, grant_id",
                (status,),
            ).fetchall()
    return [_grant(row) for row in rows]


def get_grant(database: Database, grant_id: str) -> StandingGrant | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM standing_grants WHERE grant_id = ?", (grant_id,)
        ).fetchone()
    return _grant(row) if row is not None else None


def create_grant(
    database: Database,
    *,
    tool_id: str,
    shape: shapes.Shape,
    daily_budget: int,
    evidence_snapshot: dict[str, Any],
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> StandingGrant:
    """Create one standing grant over an exact (tool, argument-shape) pair.

    The shape is validated here rather than trusted from the caller, because
    this is the only writer: an unbounded shape that reached the table would be
    open-ended standing authority, which §9 forbids outright. Eligibility is
    *not* checked here — the store records the operator's act and the evidence
    they acted on; refusing an ineligible pair is the granting surface's job
    (`harness/grants/granting.py`), where the registry and the ledger are both
    in reach.
    """
    shapes.validate(shape)
    if daily_budget <= 0:
        raise ValueError("a grant with no budget is not a grant")
    shape_sha256 = shapes.digest(shape)
    grant_id = new_id("grant")
    now = utc_now()
    with transaction(database) as connection:
        existing = connection.execute(
            "SELECT grant_id FROM standing_grants "
            "WHERE tool_id = ? AND shape_sha256 = ? AND status = 'active'",
            (tool_id, shape_sha256),
        ).fetchone()
        if existing is not None:
            raise ValueError(f"pair is already granted by {existing['grant_id']}")
        connection.execute(
            "INSERT INTO standing_grants(grant_id, tool_id, shape, shape_sha256, daily_budget, "
            "status, evidence_snapshot, granted_at, suspended_reason) "
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, NULL)",
            (
                grant_id,
                tool_id,
                json.dumps(shape, sort_keys=True),
                shape_sha256,
                daily_budget,
                json.dumps(evidence_snapshot, sort_keys=True),
                now,
            ),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="grant_created",
            payload={
                "grant_id": grant_id,
                "tool_id": tool_id,
                "shape_sha256": shape_sha256,
                "daily_budget": daily_budget,
                "clean": int(evidence_snapshot.get("clean", 0)),
            },
        )
    return StandingGrant(
        grant_id=grant_id,
        tool_id=tool_id,
        shape=dict(shape),
        shape_sha256=shape_sha256,
        daily_budget=daily_budget,
        status="active",
        evidence_snapshot=dict(evidence_snapshot),
        granted_at=now,
        suspended_reason=None,
    )


def _require(connection: sqlite3.Connection, grant_id: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM standing_grants WHERE grant_id = ?", (grant_id,)
    ).fetchone()
    if row is None:
        raise LookupError(grant_id)
    if row["status"] == "revoked":
        raise ValueError("a revoked grant is terminal")
    return row


def _suspend(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    reason: str,
    trace_id: str,
    task_id: str | None = None,
    session_id: str | None = None,
) -> None:
    """Suspend one active grant and audit it, inside the caller's transaction.

    Forfeiture is atomic with whatever discovered it (§5.1) — the correction,
    the drift detection, the disable — so there is no window in which the
    triggering evidence is durable and the authority it invalidates is not.
    """
    connection.execute(
        "UPDATE standing_grants SET status = 'suspended', suspended_reason = ? WHERE grant_id = ?",
        (reason, row["grant_id"]),
    )
    events.append(
        connection,
        trace_id=trace_id,
        session_id=session_id,
        task_id=task_id,
        event_type="grant_suspended",
        payload={
            "grant_id": row["grant_id"],
            "tool_id": row["tool_id"],
            "reason": reason,
        },
    )


def suspend_grant(
    database: Database,
    grant_id: str,
    *,
    reason: str,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> StandingGrant:
    if reason not in SUSPENSION_REASONS:
        raise ValueError(f"unknown suspension reason: {reason}")
    with transaction(database) as connection:
        row = _require(connection, grant_id)
        if row["status"] != "active":
            raise ValueError("grant is not active")
        _suspend(connection, row, reason=reason, trace_id=trace_id)
        if after_change is not None:
            after_change(connection)
    suspended = get_grant(database, grant_id)
    assert suspended is not None
    return suspended


def revoke_grant(
    database: Database,
    grant_id: str,
    *,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> StandingGrant:
    """Revoke a grant. Terminal: authority is re-created, never un-revoked."""
    with transaction(database) as connection:
        row = _require(connection, grant_id)
        connection.execute(
            "UPDATE standing_grants SET status = 'revoked' WHERE grant_id = ?", (grant_id,)
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="grant_revoked",
            payload={"grant_id": grant_id, "tool_id": row["tool_id"]},
        )
    revoked = get_grant(database, grant_id)
    assert revoked is not None
    return revoked


def reinstate_grant(
    database: Database,
    grant_id: str,
    *,
    evidence_snapshot: dict[str, Any],
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> StandingGrant:
    """Return a suspended grant to active against a fresh evidence snapshot.

    §6.6 makes reinstatement a new operator act requiring fresh eligibility
    over a fresh window. The freshness is established by the granting surface
    and recorded here: the stored snapshot is *replaced*, so the audit trail
    never shows a grant running on evidence that a correction already voided.
    """
    with transaction(database) as connection:
        row = _require(connection, grant_id)
        if row["status"] != "suspended":
            raise ValueError("only a suspended grant can be reinstated")
        connection.execute(
            "UPDATE standing_grants SET status = 'active', suspended_reason = NULL, "
            "evidence_snapshot = ? WHERE grant_id = ?",
            (json.dumps(evidence_snapshot, sort_keys=True), grant_id),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="grant_reinstated",
            payload={
                "grant_id": grant_id,
                "tool_id": row["tool_id"],
                "clean": int(evidence_snapshot.get("clean", 0)),
            },
        )
    reinstated = get_grant(database, grant_id)
    assert reinstated is not None
    return reinstated


def suspend_for_tool(
    connection: sqlite3.Connection,
    *,
    tool_id: str,
    reason: str,
    trace_id: str,
) -> list[str]:
    """Suspend every active grant on one tool, inside the caller's transaction.

    The drift and server-disable triggers of §6.6: the tool that the evidence
    was accumulated against is no longer the tool that would run.
    """
    rows = connection.execute(
        "SELECT * FROM standing_grants WHERE tool_id = ? AND status = 'active'", (tool_id,)
    ).fetchall()
    for row in rows:
        _suspend(connection, row, reason=reason, trace_id=trace_id)
    return [row["grant_id"] for row in rows]


def suspend_for_server(
    connection: sqlite3.Connection,
    *,
    server_name: str,
    reason: str,
    trace_id: str,
) -> list[str]:
    """Suspend every active grant on one MCP server's tools.

    A grant is evidence about a tool as that server served it. Disabling or
    removing the server ends that continuity, so the authority goes with it
    (§6.6) rather than waiting to be rediscovered on a re-attach.
    """
    rows = connection.execute(
        "SELECT * FROM standing_grants WHERE tool_id LIKE ? AND status = 'active'",
        (f"mcp.{server_name}.%",),
    ).fetchall()
    for row in rows:
        _suspend(connection, row, reason=reason, trace_id=trace_id)
    return [row["grant_id"] for row in rows]


def usage_for_action(database: Database, action_id: str) -> str | None:
    """Return the grant an action ran under, or ``None`` if it was confirmed."""
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT grant_id FROM grant_usage WHERE action_id = ?", (action_id,)
        ).fetchone()
    return row["grant_id"] if row is not None else None


def standing_usage(database: Database, *, day: str, grant_id: str | None = None) -> int:
    """Count one UTC day's standing executions, per grant or across all of them."""
    with closing(database.connect()) as connection:
        if grant_id is None:
            row = connection.execute(
                "SELECT COUNT(*) AS used FROM grant_usage WHERE day = ?", (day,)
            ).fetchone()
        else:
            row = connection.execute(
                "SELECT COUNT(*) AS used FROM grant_usage WHERE day = ? AND grant_id = ?",
                (day, grant_id),
            ).fetchone()
    return int(row["used"])


@dataclass(frozen=True, slots=True)
class StandingPath:
    """The §5.1 standing-execution contract, as two hooks on one transaction.

    `resolve` decides; `record` writes the usage row once the action exists to
    reference. They are separate only because SQLite enforces the foreign key —
    both run inside the dispatch's own transaction, so the decision, the budget
    it spends, and the action it authorizes commit as one.
    """

    global_cap: int

    def resolve(
        self,
        connection: sqlite3.Connection,
        *,
        tool_id: str,
        arguments: Any,
        task_id: str | None = None,
        session_id: str | None = None,
        trace_id: str,
    ) -> str | None:
        if not isinstance(arguments, dict):
            return None
        rows = connection.execute(
            "SELECT * FROM standing_grants WHERE tool_id = ? AND status = 'active'", (tool_id,)
        ).fetchall()
        matched = next(
            (row for row in rows if shapes.matches(json.loads(row["shape"]), arguments)), None
        )
        if matched is None:
            return None

        # §6.6: a run of failures forfeits the grant before it can authorize
        # another unattended call. Evaluated here so the latency is one
        # dispatch — the first call after the third failure already parks.
        recent = connection.execute(
            "SELECT status FROM actions WHERE tool_id = ? AND status IN ('completed','failed') "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (tool_id, CONSECUTIVE_FAILURE_LIMIT),
        ).fetchall()
        if len(recent) == CONSECUTIVE_FAILURE_LIMIT and all(
            row["status"] == "failed" for row in recent
        ):
            _suspend(
                connection,
                matched,
                reason="consecutive_failures",
                trace_id=trace_id,
                task_id=task_id,
                session_id=session_id,
            )
            return None

        day = utc_now()[:10]
        for scope, cap, used in (
            (
                "grant",
                int(matched["daily_budget"]),
                connection.execute(
                    "SELECT COUNT(*) AS used FROM grant_usage WHERE day = ? AND grant_id = ?",
                    (day, matched["grant_id"]),
                ).fetchone()["used"],
            ),
            (
                "global",
                self.global_cap,
                connection.execute(
                    "SELECT COUNT(*) AS used FROM grant_usage WHERE day = ?", (day,)
                ).fetchone()["used"],
            ),
        ):
            if used >= cap:
                # Exhaustion parks the action on the ordinary confirmation
                # path. The event is the operator's record; nothing the model
                # can read distinguishes this from any other parked action.
                events.append(
                    connection,
                    trace_id=trace_id,
                    session_id=session_id,
                    task_id=task_id,
                    event_type="grant_budget_exhausted",
                    payload={
                        "grant_id": matched["grant_id"],
                        "tool_id": tool_id,
                        "scope": scope,
                        "used": int(used),
                        "cap": cap,
                    },
                )
                return None
        return str(matched["grant_id"])

    def record(
        self,
        connection: sqlite3.Connection,
        *,
        grant_id: str,
        action_id: str,
        tool_id: str,
        task_id: str | None = None,
        session_id: str | None = None,
        trace_id: str,
    ) -> None:
        now = utc_now()
        connection.execute(
            "INSERT INTO grant_usage(action_id, grant_id, day, created_at) VALUES (?, ?, ?, ?)",
            (action_id, grant_id, now[:10], now),
        )
        row = connection.execute(
            "SELECT shape_sha256 FROM standing_grants WHERE grant_id = ?", (grant_id,)
        ).fetchone()
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
            event_type="grant_matched",
            payload={
                "action_id": action_id,
                "grant_id": grant_id,
                "tool_id": tool_id,
                "shape_sha256": row["shape_sha256"],
            },
        )


def standing_path(*, global_cap: int) -> StandingPath:
    """Build the standing path. Callers hold one per gateway."""
    return StandingPath(global_cap=global_cap)
