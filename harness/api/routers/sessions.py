"""Session discovery for multi-device resume (BUILD_SPEC_MOBILE §5.2)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Query

from harness.api.services import Services
from harness.store import sessions as session_store


def build_router(services: Services) -> APIRouter:
    database = services.database
    partition = services.settings.lifecycle.partition_default
    router = APIRouter()

    @router.get("/sessions")
    async def list_sessions(
        limit: int = Query(default=20, ge=1, le=100),
    ) -> list[dict[str, Any]]:
        """The sessions worth resuming, newest activity first.

        Read-only, and scoped to the configured default partition: the phone
        holds a companion credential, and Phase 8 §6.4 keeps a partition
        crossing an operator act. There is deliberately no partition
        parameter to offer one.
        """
        return [
            asdict(entry)
            for entry in session_store.recent(database, limit=limit, partition=partition)
        ]

    return router
