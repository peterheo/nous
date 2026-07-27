"""Operator-only review surfaces: session partition, lifecycle, grant ledger.

None of these routes is reachable from a declared tool-execution context, and
none of them grants anything: the grant surfaces are read-and-record only until
M36 ships.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from harness.api.dependencies import require_operator_context
from harness.api.models import CorrectionCreate, DigestResolveRequest, PartitionRequest
from harness.api.services import Services
from harness.grants import ledger as grant_ledger
from harness.ids import new_id
from harness.memory import lifecycle as memory_lifecycle
from harness.store import contradictions as contradiction_store
from harness.store import grants as grant_store
from harness.store import memories, sessions
from harness.store.db import Database

DIGEST_STATUSES = frozenset({"open", "reviewed"})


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

    return router
