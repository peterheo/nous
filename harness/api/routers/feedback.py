"""The fix list: filing what went wrong, and triaging it afterwards.

`POST /feedback` is the one companion-reachable route here
(`BUILD_SPEC_MOBILE.md` §5.1, amended 2026-08-16) — the device can say the
assistant got something wrong, which is the whole point of a loop that closes
through ordinary usage. Everything else on this router is operator-only, and
`escalate` most of all: it records a Phase 9 correction, which subtracts trust
and can suspend a standing grant. That is a management act and it stays off the
phone.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from harness.api.dependencies import require_operator_context, secret_rejector
from harness.api.models import FeedbackCreate, FeedbackResolve
from harness.api.services import Services
from harness.ids import new_id
from harness.store import feedback as feedback_store
from harness.store import grants as grant_store
from harness.store.db import transaction


def build_router(services: Services) -> APIRouter:
    database = services.database
    reject_secret = secret_rejector(database, detail="feedback rejected by secret policy")
    router = APIRouter()

    @router.post("/feedback")
    async def file_feedback(request: FeedbackCreate) -> dict[str, Any]:
        reject_secret(request)
        try:
            value = feedback_store.record(
                database,
                target_kind=request.target_kind,
                target_id=request.target_id,
                category=request.category,
                note=request.note,
                source=request.source,
                trace_id=new_id("trace"),
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown target") from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return asdict(value)

    @router.get("/feedback", dependencies=[Depends(require_operator_context)])
    async def list_feedback(
        status: str | None = "open", category: str | None = None, limit: int = 200
    ) -> dict[str, Any]:
        try:
            rows = feedback_store.list_feedback(
                database, status=status, category=category, limit=limit
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {"feedback": [asdict(row) for row in rows]}

    @router.post(
        "/feedback/{feedback_id}/resolve", dependencies=[Depends(require_operator_context)]
    )
    async def resolve_feedback(feedback_id: str, request: FeedbackResolve) -> dict[str, Any]:
        reject_secret(request)
        try:
            value = feedback_store.resolve(
                database,
                feedback_id=feedback_id,
                status=request.status,
                resolution=request.resolution,
                trace_id=new_id("trace"),
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown feedback") from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return asdict(value)

    @router.post(
        "/feedback/{feedback_id}/escalate", dependencies=[Depends(require_operator_context)]
    )
    async def escalate_feedback(feedback_id: str) -> dict[str, Any]:
        """Spend the row as Phase 9 trust evidence, with its consequences.

        The correction, the forfeiture it triggers, and the link back to this
        row commit in one transaction: §5.1 makes the first two atomic, and a
        link written afterwards could survive a crash that lost them.
        """
        row = _require(feedback_id)
        if row.target_kind != "action":
            raise HTTPException(
                status_code=422,
                detail=(
                    "only feedback about an action can be escalated; "
                    "there is no dispatch for the ledger to attribute otherwise"
                ),
            )
        if row.correction_id is not None:
            raise HTTPException(status_code=409, detail="already escalated")
        trace_id = new_id("trace")
        try:
            with transaction(database) as connection:
                correction = grant_store.record_correction_in_transaction(
                    connection,
                    action_id=row.target_id,
                    kind="flag",
                    trace_id=trace_id,
                )
                feedback_store.link_correction_in_transaction(
                    connection,
                    feedback_id=feedback_id,
                    correction_id=correction.correction_id,
                )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown action") from error
        return {
            "feedback": asdict(_require(feedback_id)),
            "correction": asdict(correction),
        }

    def _require(feedback_id: str) -> feedback_store.Feedback:
        try:
            return feedback_store.get(database, feedback_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail="unknown feedback") from error

    return router
