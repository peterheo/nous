"""Operator-only initiative surface: class management and the message inbox.

Phase 11 management and inbox surfaces. These are operator-only even for
reads: class, priority, budget, mute, and timing state must never reach a
tool-execution context or the model behind it.
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from harness.api.dependencies import require_operator_context
from harness.api.models import InitiativeClassCreate
from harness.api.services import Services
from harness.ids import new_id
from harness.initiative import classes as initiative_classes
from harness.store import initiative as initiative_store


def build_router(services: Services) -> APIRouter:
    database = services.database
    settings = services.settings
    router = APIRouter()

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
