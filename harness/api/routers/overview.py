"""Cheap counting surface for the CLI banner and `/status`.

Nothing else exposes tool inventory, and the only memory listing (`GET
/memory`) returns full rows — counting a corpus that way would ship it over
loopback on every repaint. This route answers with three `COUNT(*)`s instead.

Deliberately not in `COMPANION_ROUTES`: tool inventory and corpus size are
management facts, not something a device credential needs, and deny-by-default
classing keeps it operator-only without a second guard here.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from harness.api.services import Services
from harness.config import estimate_tokens
from harness.store import core, memories, tasks

# Statuses that render as "active": everything that has not finished.
_TERMINAL = tasks.TERMINAL_STATUSES


def build_router(services: Services) -> APIRouter:
    database = services.database
    settings = services.settings
    partition = settings.lifecycle.partition_default
    router = APIRouter()

    @router.get("/overview")
    async def overview() -> dict[str, Any]:
        """Tool, memory, and task counts. Read-only: no writes, no events, no model call."""
        registry = services.registry
        external = len(registry.dynamic_tool_ids())
        builtin = len(registry.tool_ids()) - external

        core_value = core.served(database, partition=partition)
        core_tokens = estimate_tokens(core_value.content) if core_value is not None else 0
        core_pending = core.pending(database, partition=partition) is not None

        counts = tasks.status_counts(database)
        active = sum(n for status, n in counts.items() if status not in _TERMINAL)
        total = sum(counts.values())

        return {
            "tools": {"builtin": builtin, "external": external},
            "memory": {
                "facts": memories.count_current(database),
                "core_tokens": core_tokens,
                "core_budget_tokens": settings.context.core_memory,
                "core_pending_review": core_pending,
            },
            "tasks": {"active": active, "total": total},
        }

    return router
