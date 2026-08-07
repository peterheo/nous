"""The §6.3 granting surface: what the operator may create, and what is refused.

Creating a standing grant is the act this phase exists to make possible and the
act it most needs to constrain, so the refusals live here rather than at the
call sites. There are two kinds:

*Structural* — the shape is not exhaustively bound, the tool does not exist,
its MCP snapshot is un-acked, or its data categories include outbound
third-party communication. These are properties of the request; §9 forbids the
grant outright and no amount of evidence changes that.

*Evidentiary* — the pair is not eligible. Eligibility is computed from receipts
and corrections at read time (§6.2) and confers nothing on its own; it is
checked here because §0.2 permits a grant "only after the §6.3 eligibility
evidence exists". Nothing in this module can create, widen, or reinstate
authority by itself: every function is called from an operator-only surface and
records the evidence it acted on.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from harness.config import GrantsSettings
from harness.grants import ledger, shapes
from harness.store import grants as grant_store
from harness.store import mcp as mcp_store
from harness.store.db import Database

# §6.3/§9: a grant can never cover outbound third-party communication in this
# phase. The check is on the tool's declared data categories rather than on a
# name list, so a newly attached mailer is refused without anyone remembering
# to add it here.
OUTBOUND_CATEGORIES = frozenset(
    {"outbound_communication", "email_send", "message_send", "third_party_message"}
)


class GrantRefused(ValueError):  # noqa: N818 - a refusal, not an error condition
    """A refusal to create or reinstate. ``reason`` is the audited slug."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Evidence:
    shape: shapes.Shape
    snapshot: dict[str, Any]


def _thresholds(settings: GrantsSettings) -> dict[str, int]:
    return {
        "min_clean": settings.eligibility_min_clean,
        "min_days": settings.eligibility_min_days,
        "max_corrections": settings.eligibility_max_corrections,
    }


def _check_tool(database: Database, registry: Any, tool_id: str) -> None:
    spec = registry.get(tool_id)
    if spec is None:
        raise GrantRefused("tool_not_registered")
    if OUTBOUND_CATEGORIES & set(spec.data_categories):
        raise GrantRefused("outbound_communication_ineligible")
    if spec.mcp_server_id is not None:
        tool_name = tool_id.split(".", 2)[2]
        snapshot = mcp_store.get_snapshot(database, spec.mcp_server_id, tool_name)
        policy = mcp_store.get_policy(database, spec.mcp_server_id, tool_name)
        if (
            snapshot is None
            or policy is None
            or policy.acked_snapshot_sha256 != snapshot.snapshot_sha256
        ):
            raise GrantRefused("mcp_snapshot_not_acked")


def _require_eligible(
    database: Database, settings: GrantsSettings, *, tool_id: str, shape_sha256: str
) -> Evidence:
    rows = ledger.evidence(database, **_thresholds(settings))
    row = next(
        (r for r in rows if r.tool_id == tool_id and r.shape_sha256 == shape_sha256),
        None,
    )
    if row is None:
        raise GrantRefused("no_evidence_for_pair")
    if not row.eligible:
        raise GrantRefused("pair_not_eligible")
    return Evidence(
        shape=row.shape,
        snapshot={
            "clean": row.clean,
            "corrections": row.corrections,
            "span_days": round(row.span_days, 3),
            "first_at": row.first_at,
            "last_at": row.last_at,
        },
    )


def create(
    database: Database,
    registry: Any,
    settings: GrantsSettings,
    *,
    tool_id: str,
    shape_sha256: str,
    daily_budget: int | None,
    trace_id: str,
) -> grant_store.StandingGrant:
    """Grant standing authority over one eligible pair.

    The operator names the pair by its ledger digest, not by writing a shape:
    the shape granted is exactly the one the evidence was accumulated against,
    which removes the §7 risk row's drafting error — an operator cannot widen a
    shape by mistyping it, because they never type it.
    """
    if not settings.enabled:
        raise GrantRefused("grants_disabled")
    _check_tool(database, registry, tool_id)
    evidence = _require_eligible(database, settings, tool_id=tool_id, shape_sha256=shape_sha256)
    return grant_store.create_grant(
        database,
        tool_id=tool_id,
        shape=evidence.shape,
        daily_budget=settings.default_daily_budget if daily_budget is None else daily_budget,
        evidence_snapshot=evidence.snapshot,
        trace_id=trace_id,
    )


def reinstate(
    database: Database,
    registry: Any,
    settings: GrantsSettings,
    *,
    grant_id: str,
    trace_id: str,
) -> grant_store.StandingGrant:
    """Return a suspended grant to active, against freshly re-earned evidence.

    §6.6 requires fresh eligibility over a fresh window, and the ledger already
    gives exactly that: a correction resets the pair's window at the moment it
    was recorded, so evidence accumulated before the forfeiture cannot qualify
    the pair again. Reinstatement therefore needs no special window arithmetic
    — it asks the same question `create` asks, and gets a different answer only
    once new clean executions exist.
    """
    if not settings.enabled:
        raise GrantRefused("grants_disabled")
    grant = grant_store.get_grant(database, grant_id)
    if grant is None:
        raise LookupError(grant_id)
    if grant.status != "suspended":
        raise GrantRefused("grant_is_not_suspended")
    _check_tool(database, registry, grant.tool_id)
    evidence = _require_eligible(
        database, settings, tool_id=grant.tool_id, shape_sha256=grant.shape_sha256
    )
    return grant_store.reinstate_grant(
        database, grant_id, evidence_snapshot=evidence.snapshot, trace_id=trace_id
    )
