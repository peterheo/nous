"""Operator surface for registering and policing MCP servers."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from harness.api.dependencies import feature_operator_dependency, secret_rejector
from harness.api.models import MCPPolicyPut, MCPServerCreate
from harness.api.services import Services
from harness.diagnostics import describe_error, get_logger
from harness.ids import new_id
from harness.mcp.manager import ServerConfig
from harness.store import events
from harness.store import mcp as mcp_store
from harness.store.db import transaction

_log = get_logger("api")

FORBIDDEN_PURPOSES = ("payment", "financial", "account creation")


def build_router(services: Services) -> APIRouter:
    database = services.database
    settings = services.settings
    manager = services.mcp_manager

    require_mcp_operator = feature_operator_dependency(
        lambda: settings.mcp.enabled, disabled_detail="MCP is disabled"
    )
    reject_secret = secret_rejector(database, detail="MCP input rejected by secret policy")
    router = APIRouter(dependencies=[Depends(require_mcp_operator)])

    @router.get("/mcp/servers")
    async def list_mcp_servers() -> list[dict[str, Any]]:
        return [asdict(server) for server in mcp_store.list_servers(database)]

    @router.post("/mcp/servers")
    async def add_mcp_server(request: MCPServerCreate) -> dict[str, Any]:
        reject_secret(request)
        purpose = request.purpose.lower().replace("-", " ")
        if any(value in purpose for value in FORBIDDEN_PURPOSES):
            raise HTTPException(status_code=422, detail="forbidden MCP server purpose")
        try:
            if request.transport == "http":
                ServerConfig.http(request.name, request.url or "", purpose=request.purpose)
            else:
                ServerConfig.stdio(
                    request.name,
                    request.command or "",
                    request.args,
                    env=request.env,
                    purpose=request.purpose,
                    state_dir=settings.workspace.root / ".mcp" / request.name,
                )
            server = mcp_store.add_server(
                database,
                name=request.name,
                transport=request.transport,
                url=request.url,
                command=request.command,
                args=request.args,
                env=request.env,
                credential_ref=request.credential_ref,
                purpose=request.purpose,
                trace_id=new_id("trace"),
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return asdict(server)

    @router.delete("/mcp/servers/{name}")
    async def remove_mcp_server(name: str) -> dict[str, Any]:
        try:
            server = mcp_store.remove_server(database, name, trace_id=new_id("trace"))
        except mcp_store.MCPServerNotFound as error:
            raise HTTPException(status_code=404, detail="MCP server not found") from error
        await manager.disconnect(server.name)
        return asdict(server)

    @router.post("/mcp/servers/{name}/enable")
    async def enable_mcp_server(name: str) -> dict[str, Any]:
        try:
            server = mcp_store.set_enabled(database, name, True, trace_id=new_id("trace"))
        except mcp_store.MCPServerNotFound as error:
            raise HTTPException(status_code=404, detail="MCP server not found") from error
        try:
            await manager.connect(services.mcp_server_config(server))
        except Exception as error:
            fields = describe_error(error)
            _log.warning(
                "enabling MCP server %s failed (%s): %s",
                name,
                fields["error_type"],
                fields["error_detail"],
            )
            mcp_store.set_enabled(database, name, False, trace_id=new_id("trace"))
            raise HTTPException(status_code=502, detail="MCP server connection failed") from error
        return asdict(server)

    @router.post("/mcp/servers/{name}/disable")
    async def disable_mcp_server(name: str) -> dict[str, Any]:
        try:
            server = mcp_store.set_enabled(database, name, False, trace_id=new_id("trace"))
        except mcp_store.MCPServerNotFound as error:
            raise HTTPException(status_code=404, detail="MCP server not found") from error
        await manager.disconnect(server.name)
        return asdict(server)

    @router.post("/mcp/servers/{name}/test")
    async def test_mcp_server(name: str) -> dict[str, Any]:
        server = mcp_store.get_server(database, name)
        if server is None:
            raise HTTPException(status_code=404, detail="MCP server not found")
        try:
            tools = await manager.connect(services.mcp_server_config(server))
        except Exception as error:
            raise HTTPException(status_code=502, detail="MCP server connection failed") from error
        if not server.enabled:
            await manager.disconnect(server.name)
        return {
            "name": server.name,
            "tool_count": len(tools),
            "tools": [asdict(tool) for tool in tools],
        }

    @router.put("/mcp/servers/{name}/policy/{tool_name}")
    async def set_mcp_policy(name: str, tool_name: str, request: MCPPolicyPut) -> dict[str, Any]:
        reject_secret(request)
        server = mcp_store.get_server(database, name)
        if server is None:
            raise HTTPException(status_code=404, detail="MCP server not found")
        try:
            policy = mcp_store.set_policy(
                database,
                server.server_id,
                tool_name,
                trace_id=new_id("trace"),
                **request.model_dump(),
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if server.enabled and hasattr(manager, "reconnect"):
            try:
                await manager.reconnect(server.name)
            except Exception as error:
                raise HTTPException(status_code=502, detail="MCP policy refresh failed") from error
        return asdict(policy)

    @router.post("/mcp/servers/{name}/ack/{tool_name}")
    async def ack_mcp_policy(name: str, tool_name: str) -> dict[str, Any]:
        server = mcp_store.get_server(database, name)
        if server is None:
            raise HTTPException(status_code=404, detail="MCP server not found")
        try:
            policy = mcp_store.ack_snapshot(
                database, server.server_id, tool_name, trace_id=new_id("trace")
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="MCP tool snapshot not found") from error
        # The acknowledgment is the second half of one operator act, and since
        # 2026-08-08 it is the half that decides `parallel_safe`: a policy set
        # while the tool is still unacknowledged registers ineligible. Refresh
        # on the same terms as the policy write, or the registry keeps serving
        # the answer from before the operator finished.
        if server.enabled and hasattr(manager, "reconnect"):
            try:
                await manager.reconnect(server.name)
            except Exception as error:
                raise HTTPException(status_code=502, detail="MCP policy refresh failed") from error
        return asdict(policy)

    return router


async def connect_enabled_servers(services: Services) -> None:
    """Attach every enabled MCP server at startup, recording each failure.

    A server that will not connect must not stop the application from serving:
    the event row is what makes the failure visible afterwards.
    """
    for server in mcp_store.list_servers(services.database):
        if not server.enabled:
            continue
        try:
            await services.mcp_manager.connect(services.mcp_server_config(server))
        except Exception as error:
            fields = describe_error(error)
            _log.warning(
                "MCP server %s failed to connect at startup (%s): %s",
                server.name,
                fields["error_type"],
                fields["error_detail"],
            )
            with transaction(services.database) as connection:
                events.append(
                    connection,
                    trace_id=new_id("trace"),
                    event_type="mcp_server_connect_failed",
                    payload={"name": server.name, "server_id": server.server_id, **fields},
                )
