"""Operator surface over durable memory and the core memory block."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from harness.api.dependencies import record_secret_rejection, require_operator_context
from harness.api.models import (
    CorePut,
    CoreResponse,
    LifecycleStatusRequest,
    MemoryCreate,
    MemoryPatch,
    MemoryResponse,
    PartitionRequest,
    core_response,
    memory_response,
)
from harness.api.services import Services
from harness.config import estimate_tokens
from harness.ids import new_id
from harness.memory import answers, secrets
from harness.memory import lifecycle as memory_lifecycle
from harness.store import artifacts as artifact_store
from harness.store import core, memories

LIFECYCLE_FILTERS = frozenset({"active", "stale", "archived", "all"})


def build_router(services: Services) -> APIRouter:
    database = services.database
    settings = services.settings
    router = APIRouter()

    def partition_or_422(partition: str) -> str:
        if partition not in memories.PARTITIONS:
            raise HTTPException(status_code=422, detail="unknown partition")
        return partition

    def reject_secret_value(*values: str, detail: str) -> None:
        for value in values:
            match = secrets.check(value)
            if match is not None:
                record_secret_rejection(database, match.pattern)
                raise HTTPException(status_code=400, detail=detail)

    @router.get("/memory", response_model=list[MemoryResponse])
    async def list_memory(
        q: str | None = None, lifecycle: str = "active", partition: str | None = None
    ) -> list[MemoryResponse]:
        if lifecycle not in LIFECYCLE_FILTERS:
            raise HTTPException(status_code=422, detail="unknown lifecycle filter")
        if partition is not None and partition not in memories.PARTITIONS:
            raise HTTPException(status_code=422, detail="unknown partition filter")
        # The operator surface is the one place §6.4 allows cross-partition
        # visibility; it defaults to every partition and filters on request.
        return [
            memory_response(memory)
            for memory in memories.search_current(
                database, q, lifecycle_status=lifecycle, partition=partition
            )
        ]

    @router.post(
        "/memory/{memory_id}/lifecycle",
        response_model=MemoryResponse,
        dependencies=[Depends(require_operator_context)],
    )
    async def set_memory_lifecycle(
        memory_id: str, request: LifecycleStatusRequest
    ) -> MemoryResponse:
        try:
            memory = memory_lifecycle.set_status(
                database, memory_id, request.status, trace_id=new_id("trace")
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="memory not found") from error
        return memory_response(memory)

    # §6.4/§9: partition assignment is corrected by the operator only. A tool
    # execution is never the operator.
    @router.post(
        "/memory/{memory_id}/partition",
        response_model=MemoryResponse,
        dependencies=[Depends(require_operator_context)],
    )
    async def set_memory_partition(memory_id: str, request: PartitionRequest) -> MemoryResponse:
        try:
            memory = memory_lifecycle.set_partition(
                database, memory_id, request.partition, trace_id=new_id("trace")
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="memory not found") from error
        return memory_response(memory)

    @router.post(
        "/memory",
        response_model=MemoryResponse,
        dependencies=[Depends(require_operator_context)],
    )
    async def create_memory(request: MemoryCreate) -> MemoryResponse:
        if request.type != "semantic":
            raise HTTPException(status_code=422, detail="M6 accepts semantic memories only")
        reject_secret_value(
            request.value, request.subject_key, detail="memory rejected by secret policy"
        )
        result = memories.write_candidate(
            database,
            subject_key=request.subject_key,
            value=request.value,
            memory_type=request.type,
            source_type="user_statement",
            confidence="explicit",
            source_span=request.value,
            source_event_id=None,
            trace_id=new_id("trace"),
            session_id=None,
            pinned_by_user=request.pinned_by_user,
        )
        if result.status == "conflict" or result.memory is None:
            raise HTTPException(status_code=409, detail=result.status)
        return memory_response(result.memory)

    @router.post(
        "/memory/{memory_id}/confirm",
        dependencies=[Depends(require_operator_context)],
    )
    async def confirm_memory_claim(memory_id: str) -> MemoryResponse:
        try:
            promoted = answers.confirm_claim(database, memory_id, trace_id=new_id("trace"))
        except LookupError as error:
            raise HTTPException(status_code=404, detail="memory not found") from error
        except answers.NotConfirmableError as error:
            raise HTTPException(
                status_code=409, detail="only a live assistant claim can be confirmed"
            ) from error
        return memory_response(promoted)

    @router.get("/memory/{memory_id}/provenance")
    async def memory_provenance(memory_id: str) -> dict[str, Any]:
        try:
            memory = memories.get(database, memory_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail="memory not found") from error
        artifact = artifact_store.get_for_memory(database, memory_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact provenance not found")
        return {
            "memory": asdict(memory),
            "artifact": asdict(artifact),
            "sources": [
                asdict(source) for source in artifact_store.list_sources(database, memory_id)
            ],
        }

    @router.patch(
        "/memory/{memory_id}",
        response_model=MemoryResponse,
        dependencies=[Depends(require_operator_context)],
    )
    async def patch_memory(memory_id: str, request: MemoryPatch) -> MemoryResponse:
        try:
            old = memories.get(database, memory_id)
            if request.value is not None and request.value != old.value:
                reject_secret_value(request.value, detail="memory rejected by secret policy")
                result = memories.write_candidate(
                    database,
                    subject_key=old.subject_key,
                    value=request.value,
                    memory_type=old.type,
                    source_type="user_statement",
                    confidence="explicit",
                    source_span=request.value,
                    source_event_id=None,
                    trace_id=new_id("trace"),
                    session_id=None,
                    pinned_by_user=(
                        request.pinned_by_user
                        if request.pinned_by_user is not None
                        else old.pinned_by_user
                    ),
                    allow_pinned_supersession=True,
                    expected_current_id=memory_id,
                    # An edit rewrites content, never partition membership.
                    partition=old.partition,
                )
                if result.memory is None:
                    raise HTTPException(status_code=409, detail=result.status)
                return memory_response(result.memory)
            if request.pinned_by_user is None:
                return memory_response(old)
            return memory_response(
                memories.update_pin(
                    database,
                    memory_id,
                    request.pinned_by_user,
                    trace_id=new_id("trace"),
                )
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="memory not found") from error

    @router.delete(
        "/memory/{memory_id}",
        status_code=204,
        dependencies=[Depends(require_operator_context)],
    )
    async def delete_memory(memory_id: str) -> None:
        try:
            memories.delete(database, memory_id, trace_id=new_id("trace"))
        except LookupError as error:
            raise HTTPException(status_code=404, detail="memory not found") from error

    @router.get("/core-memory", response_model=CoreResponse | None)
    async def get_core_memory(partition: str = "personal") -> CoreResponse | None:
        value = core.served(database, partition=partition_or_422(partition))
        return core_response(value) if value else None

    @router.get("/core-memory/pending", response_model=CoreResponse | None)
    async def get_pending_core_memory(partition: str = "personal") -> CoreResponse | None:
        value = core.pending(database, partition=partition_or_422(partition))
        return core_response(value) if value else None

    @router.put(
        "/core-memory",
        response_model=CoreResponse,
        dependencies=[Depends(require_operator_context)],
    )
    async def put_core_memory(request: CorePut, partition: str = "personal") -> CoreResponse:
        reject_secret_value(request.content, detail="core memory rejected by secret policy")
        if estimate_tokens(request.content) > settings.context.core_memory:
            raise HTTPException(status_code=422, detail="core memory exceeds token budget")
        return core_response(
            core.user_edit(
                database,
                request.content,
                trace_id=new_id("trace"),
                partition=partition_or_422(partition),
            )
        )

    @router.post(
        "/core-memory/approve",
        response_model=CoreResponse,
        dependencies=[Depends(require_operator_context)],
    )
    async def approve_core_memory(partition: str = "personal") -> CoreResponse:
        try:
            return core_response(
                core.approve(
                    database, trace_id=new_id("trace"), partition=partition_or_422(partition)
                )
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="no pending core memory") from error

    return router
