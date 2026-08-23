"""Operator-only grants surface: eligibility, corrections, and standing grants.

None of these routes is reachable from a declared tool-execution context. Since
M36 one of them does grant something — `POST /grants` is the only way a standing
grant comes into existence anywhere in the system, and it refuses far more often
than it accepts (BUILD_SPEC_PHASE9 §6.3).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from harness.api.dependencies import require_operator_context
from harness.api.models import CorrectionCreate, GrantCreate
from harness.api.services import Services
from harness.grants import granting
from harness.grants import ledger as grant_ledger
from harness.ids import new_id, utc_now
from harness.store import grants as grant_store
from harness.store.db import Database


def _grant_detail(database: Database, grant: grant_store.StandingGrant) -> dict[str, Any]:
    """Render a grant for the operator. The shape is shown; it is *their* shape.

    Argument values are withheld from the eligibility report because a pair
    there is only a candidate, but a grant the operator created is authority
    they must be able to read back exactly — an unreadable grant cannot be
    audited or revoked with confidence.
    """
    return {
        "grant_id": grant.grant_id,
        "tool_id": grant.tool_id,
        "shape": grant.shape,
        "shape_sha256": grant.shape_sha256,
        "daily_budget": grant.daily_budget,
        "status": grant.status,
        "suspended_reason": grant.suspended_reason,
        "evidence_snapshot": grant.evidence_snapshot,
        "granted_at": grant.granted_at,
        "used_today": grant_store.standing_usage(
            database, day=utc_now()[:10], grant_id=grant.grant_id
        ),
    }


def build_router(services: Services) -> APIRouter:
    database = services.database
    settings = services.settings
    router = APIRouter()

    # Phase 9 §6.2/§6.5 — operator surface only. The ledger is never reachable
    # from a tool-execution context, never named in model context, and grants
    # nothing: eligibility only makes a pair visible here.
    @router.get("/grants/eligibility", dependencies=[Depends(require_operator_context)])
    async def grant_eligibility(eligible_only: bool = False) -> dict[str, Any]:
        rows = grant_ledger.evidence(
            database,
            min_clean=settings.grants.eligibility_min_clean,
            min_days=settings.grants.eligibility_min_days,
            max_corrections=settings.grants.eligibility_max_corrections,
        )
        if eligible_only:
            rows = [row for row in rows if row.eligible]
        return {
            "thresholds": {
                "min_clean": settings.grants.eligibility_min_clean,
                "min_days": settings.grants.eligibility_min_days,
                "max_corrections": settings.grants.eligibility_max_corrections,
            },
            # Argument values never leave the store through this surface; the
            # shape digest is the operator's handle on a pair.
            "pairs": [
                {
                    "tool_id": row.tool_id,
                    "shape_sha256": row.shape_sha256,
                    "clean": row.clean,
                    "corrections": row.corrections,
                    "first_at": row.first_at,
                    "last_at": row.last_at,
                    "span_days": round(row.span_days, 3),
                    "reset_at": row.reset_at,
                    "eligible": row.eligible,
                }
                for row in rows
            ],
        }

    @router.post("/grants/corrections", dependencies=[Depends(require_operator_context)])
    async def record_correction(request: CorrectionCreate) -> dict[str, Any]:
        try:
            correction = grant_store.record_correction(
                database,
                action_id=request.action_id,
                kind=request.kind,
                trace_id=new_id("trace"),
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown action") from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {
            "correction_id": correction.correction_id,
            "action_id": correction.action_id,
            "kind": correction.kind,
            "created_at": correction.created_at,
        }

    # §6.3 granting. Operator-only like every route above it, and refusing is
    # the common case by design: a pair that has not earned eligibility gets
    # 409, not a grant.
    @router.get("/grants", dependencies=[Depends(require_operator_context)])
    async def list_grants() -> dict[str, Any]:
        return {
            "enabled": settings.grants.enabled,
            "global_daily_standing_cap": settings.grants.global_daily_standing_cap,
            "used_today": grant_store.standing_usage(database, day=utc_now()[:10]),
            "grants": [
                _grant_detail(database, grant) for grant in grant_store.list_grants(database)
            ],
        }

    @router.post("/grants", dependencies=[Depends(require_operator_context)])
    async def create_grant(request: GrantCreate) -> dict[str, Any]:
        try:
            grant = granting.create(
                database,
                services.registry,
                settings.grants,
                tool_id=request.tool_id,
                shape_sha256=request.shape_sha256,
                daily_budget=request.daily_budget,
                trace_id=new_id("trace"),
            )
        except granting.GrantRefused as refusal:
            raise HTTPException(status_code=409, detail=refusal.reason) from refusal
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return _grant_detail(database, grant)

    @router.post("/grants/{grant_id}/revoke", dependencies=[Depends(require_operator_context)])
    async def revoke_grant(grant_id: str) -> dict[str, Any]:
        try:
            grant = grant_store.revoke_grant(database, grant_id, trace_id=new_id("trace"))
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown grant") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return _grant_detail(database, grant)

    @router.post("/grants/{grant_id}/reinstate", dependencies=[Depends(require_operator_context)])
    async def reinstate_grant(grant_id: str) -> dict[str, Any]:
        try:
            grant = granting.reinstate(
                database,
                services.registry,
                settings.grants,
                grant_id=grant_id,
                trace_id=new_id("trace"),
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown grant") from error
        except granting.GrantRefused as refusal:
            raise HTTPException(status_code=409, detail=refusal.reason) from refusal
        return _grant_detail(database, grant)

    return router
