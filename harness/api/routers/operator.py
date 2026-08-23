"""Operator-only surfaces: session partition and lifecycle.

None of these routes is reachable from a declared tool-execution context.
Grants live in ``harness/api/routers/grants.py`` and initiative management in
``harness/api/routers/initiative.py``; both are operator-only surfaces too,
split out here because each is its own domain.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from harness.api.dependencies import require_operator_context
from harness.api.models import DigestResolveRequest, PartitionRequest
from harness.api.services import Services
from harness.ids import new_id
from harness.memory import lifecycle as memory_lifecycle
from harness.store import contradictions as contradiction_store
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
    router = APIRouter()

    # §9: session partition context is set here and by the CLI flag that calls
    # here — never from model output, retrieved memory, or a tool observation.
    @router.post(
        "/session/{session_id}/partition", dependencies=[Depends(require_operator_context)]
    )
    async def set_session_partition(session_id: str, request: PartitionRequest) -> dict[str, Any]:
        session = sessions.set_partition(
            database, session_id, request.partition, trace_id=new_id("trace")
        )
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

    return router
