"""Operator surface for passive-ingestion sources and their review queue."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException

from harness.api.dependencies import feature_operator_dependency, secret_rejector
from harness.api.models import IngestReviewResolve, IngestSourceCreate, IngestSourceToolsPut
from harness.api.services import Services
from harness.config import Settings
from harness.ids import new_id
from harness.store import ingest as ingest_store
from harness.store import mcp as mcp_store
from harness.store.db import Database


def _require_discovered_tools(database: Database, server_id: str, tools: list[str]) -> None:
    """An allowlist may only name tools the server has actually advertised."""
    missing = [tool for tool in tools if mcp_store.get_snapshot(database, server_id, tool) is None]
    if missing:
        raise ValueError(f"MCP ingest tools are not discovered: {sorted(set(missing))}")


def validate_ingest_transport(
    database: Database, settings: Settings, request: IngestSourceCreate
) -> None:
    if request.transport == "mcp":
        server = mcp_store.get_server(database, request.transport_ref)
        if server is None:
            raise ValueError("MCP source server is not attached")
        if not request.tools:
            raise ValueError("MCP ingest source requires a tool allowlist")
        _require_discovered_tools(database, server.server_id, request.tools)
        return
    if request.tools:
        raise ValueError("web_fetch source cannot declare MCP tools")
    if request.transport != "web_fetch":
        raise ValueError("invalid ingest transport")
    target = urlsplit(request.transport_ref)
    if (
        target.scheme != "https"
        or not target.hostname
        or target.username is not None
        or target.password is not None
        or target.hostname not in settings.egress.allowed_hosts
    ):
        raise ValueError("web_fetch source target is not allowlisted")


def validate_ingest_tools(
    database: Database, source: ingest_store.IngestSource, tools: list[str]
) -> None:
    if source.transport != "mcp":
        raise ValueError("only MCP sources have tool allowlists")
    server = mcp_store.get_server(database, source.transport_ref)
    if server is None:
        raise ValueError("MCP source server is not attached")
    if not tools:
        raise ValueError("MCP ingest source requires a tool allowlist")
    _require_discovered_tools(database, server.server_id, tools)


def build_router(services: Services) -> APIRouter:
    database = services.database
    settings = services.settings

    require_ingest_operator = feature_operator_dependency(
        lambda: settings.ingest.enabled, disabled_detail="ingestion is disabled"
    )
    reject_secret = secret_rejector(database, detail="ingest input rejected by secret policy")
    router = APIRouter(dependencies=[Depends(require_ingest_operator)])

    @router.get("/ingest/source")
    async def list_ingest_sources() -> list[dict[str, Any]]:
        return [asdict(value) for value in ingest_store.list_sources(database)]

    @router.post("/ingest/source")
    async def create_ingest_source(request: IngestSourceCreate) -> dict[str, Any]:
        reject_secret(request)
        try:
            validate_ingest_transport(database, settings, request)
            value = ingest_store.create_source(
                database,
                name=request.name,
                transport=request.transport,
                transport_ref=request.transport_ref,
                purpose=request.purpose,
                tool_allowlist=tuple(request.tools),
                schedule_id=request.schedule_id,
                sensitivity_default=request.sensitivity_default,
                trace_id=new_id("trace"),
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return asdict(value)

    @router.put("/ingest/source/{source_id}/tools")
    async def update_ingest_source_tools(
        source_id: str, request: IngestSourceToolsPut
    ) -> dict[str, Any]:
        reject_secret(request)
        source = ingest_store.get_source(database, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="ingest source not found")
        try:
            validate_ingest_tools(database, source, request.tools)
            value = ingest_store.set_source_tools(
                database,
                source.source_id,
                tuple(request.tools),
                purpose=request.purpose,
                trace_id=new_id("trace"),
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return asdict(value)

    @router.post("/ingest/source/{source_id}/disable")
    async def disable_ingest_source(source_id: str) -> dict[str, Any]:
        try:
            value = ingest_store.disable_source(database, source_id, trace_id=new_id("trace"))
        except ingest_store.IngestSourceNotFound as error:
            raise HTTPException(status_code=404, detail="ingest source not found") from error
        return asdict(value)

    @router.get("/ingest/review")
    async def list_ingest_reviews() -> list[dict[str, Any]]:
        return [asdict(value) for value in ingest_store.list_reviews(database)]

    @router.post("/ingest/review/{review_id}/resolve")
    async def resolve_ingest_review(review_id: str, request: IngestReviewResolve) -> dict[str, Any]:
        try:
            value = ingest_store.resolve_review(
                database,
                review_id,
                resolution=request.resolution,
                trace_id=new_id("trace"),
                core_token_budget=settings.context.core_memory,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="ingest review not found") from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return asdict(value)

    return router
