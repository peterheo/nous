"""Operator-only surfaces: session partition, lifecycle, grants, initiative.

None of these routes is reachable from a declared tool-execution context. Since
M36 one of them does grant something — `POST /grants` is the only way a standing
grant comes into existence anywhere in the system, and it refuses far more often
than it accepts (BUILD_SPEC_PHASE9 §6.3).
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from harness.api.dependencies import require_operator_context
from harness.api.models import (
    CorrectionCreate,
    DigestResolveRequest,
    GrantCreate,
    InitiativeClassCreate,
    PartitionRequest,
)
from harness.api.services import Services
from harness.grants import granting
from harness.grants import ledger as grant_ledger
from harness.ids import new_id, utc_now
from harness.initiative import classes as initiative_classes
from harness.memory import lifecycle as memory_lifecycle
from harness.store import contradictions as contradiction_store
from harness.store import grants as grant_store
from harness.store import initiative as initiative_store
from harness.store import memories, sessions
from harness.store.db import Database

DIGEST_STATUSES = frozenset({"open", "reviewed"})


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


def digest_item_detail(database: Database, item: contradiction_store.DigestItem) -> dict[str, Any]:
    detail: dict[str, Any] = {
        "memory_id_a": item.memory_id_a,
        "memory_id_b": item.memory_id_b,
        "detected_at": item.detected_at,
        "resolution": item.resolution,
        "suggested_resolution": item.suggested_resolution,
    }
    # The operator surface shows both contents — §9 requires the operator
    # to see them when a human-stated fact is involved.
    for side, memory_id in (("a", item.memory_id_a), ("b", item.memory_id_b)):
        try:
            memory = memories.get(database, memory_id)
        except LookupError:
            continue
        detail[f"subject_key_{side}"] = memory.subject_key
        detail[f"value_{side}"] = memory.value
        detail[f"source_type_{side}"] = memory.source_type
    return detail


def build_router(services: Services) -> APIRouter:
    database = services.database
    settings = services.settings
    router = APIRouter()

    # §9: session partition context is set here and by the CLI flag that calls
    # here — never from model output, retrieved memory, or a tool observation.
    @router.post(
        "/session/{session_id}/partition", dependencies=[Depends(require_operator_context)]
    )
    async def set_session_partition(session_id: str, request: PartitionRequest) -> dict[str, Any]:
        try:
            session = sessions.set_partition(
                database, session_id, request.partition, trace_id=new_id("trace")
            )
        except sessions.SessionNotFound as error:
            raise HTTPException(status_code=404, detail="unknown session") from error
        return {"session_id": session.session_id, "partition": session.partition}

    @router.get("/lifecycle/report")
    async def lifecycle_report() -> dict[str, Any]:
        return memory_lifecycle.expiry_report(database)

    @router.get("/lifecycle/digests")
    async def list_contradiction_digests(status: str | None = None) -> list[dict[str, Any]]:
        if status is not None and status not in DIGEST_STATUSES:
            raise HTTPException(status_code=422, detail="unknown digest status")
        return [
            {
                "digest_id": digest.digest_id,
                "created_at": digest.created_at,
                "status": digest.status,
                "reviewed_at": digest.reviewed_at,
                "items": [
                    digest_item_detail(database, item)
                    for item in contradiction_store.list_items(database, digest.digest_id)
                ],
            }
            for digest in contradiction_store.list_digests(database, status=status)
        ]

    @router.post(
        "/lifecycle/digest/{digest_id}/resolve",
        dependencies=[Depends(require_operator_context)],
    )
    async def resolve_contradiction(
        digest_id: str, request: DigestResolveRequest
    ) -> dict[str, Any]:
        try:
            item = contradiction_store.resolve(
                database,
                digest_id,
                memory_id_a=request.memory_id_a,
                memory_id_b=request.memory_id_b,
                resolution=request.resolution,
                trace_id=new_id("trace"),
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="digest item not found") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return digest_item_detail(database, item)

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

    # Phase 11 management and inbox surfaces. These are operator-only even for
    # reads: class, priority, budget, mute, and timing state must never reach a
    # tool-execution context or the model behind it.
    @router.get("/initiative", dependencies=[Depends(require_operator_context)])
    async def initiative_status() -> dict[str, Any]:
        return {
            "enabled": settings.initiative.enabled,
            "global_muted": initiative_store.global_muted(database),
            "quiet_hours": list(settings.initiative.quiet_hours),
            "global_daily_budget": settings.initiative.global_daily_budget,
            "classes": [
                {
                    **asdict(message_class),
                    "contract": asdict(initiative_classes.contract(message_class.class_id)),
                }
                for message_class in initiative_store.list_classes(database)
            ],
        }

    @router.post("/initiative/classes", dependencies=[Depends(require_operator_context)])
    async def ratify_initiative_class(request: InitiativeClassCreate) -> dict[str, Any]:
        try:
            message_class = initiative_store.ratify_class(
                database,
                class_id=request.class_id,
                daily_budget=(
                    request.daily_budget
                    if request.daily_budget is not None
                    else settings.initiative.default_class_daily_budget
                ),
                priority=request.priority,
                trace_id=new_id("trace"),
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {
            **asdict(message_class),
            "contract": asdict(initiative_classes.contract(message_class.class_id)),
        }

    @router.post(
        "/initiative/classes/{class_id}/mute",
        dependencies=[Depends(require_operator_context)],
    )
    async def mute_initiative_class(class_id: str) -> dict[str, Any]:
        try:
            return asdict(
                initiative_store.set_class_muted(database, class_id, True, trace_id=new_id("trace"))
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown message class") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post(
        "/initiative/classes/{class_id}/unmute",
        dependencies=[Depends(require_operator_context)],
    )
    async def unmute_initiative_class(class_id: str) -> dict[str, Any]:
        try:
            return asdict(
                initiative_store.set_class_muted(
                    database, class_id, False, trace_id=new_id("trace")
                )
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown message class") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post(
        "/initiative/classes/{class_id}/retire",
        dependencies=[Depends(require_operator_context)],
    )
    async def retire_initiative_class(class_id: str) -> dict[str, Any]:
        try:
            return asdict(
                initiative_store.retire_class(database, class_id, trace_id=new_id("trace"))
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown message class") from error

    @router.post("/initiative/mute", dependencies=[Depends(require_operator_context)])
    async def mute_initiative() -> dict[str, bool]:
        return {
            "global_muted": initiative_store.set_global_muted(
                database, True, trace_id=new_id("trace")
            )
        }

    @router.post("/initiative/unmute", dependencies=[Depends(require_operator_context)])
    async def unmute_initiative() -> dict[str, bool]:
        return {
            "global_muted": initiative_store.set_global_muted(
                database, False, trace_id=new_id("trace")
            )
        }

    @router.get("/initiative/inbox", dependencies=[Depends(require_operator_context)])
    async def initiative_inbox(unread_only: bool = False) -> list[dict[str, Any]]:
        return [
            asdict(message)
            for message in initiative_store.list_messages(database, unread_only=unread_only)
        ]

    @router.post(
        "/initiative/inbox/{message_id}/read",
        dependencies=[Depends(require_operator_context)],
    )
    async def read_initiative_message(message_id: str) -> dict[str, Any]:
        try:
            return asdict(
                initiative_store.mark_read(database, message_id, trace_id=new_id("trace"))
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown message") from error

    return router
