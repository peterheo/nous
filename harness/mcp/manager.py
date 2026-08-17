"""Lifecycle manager for operator-ratified MCP server sessions."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from harness.config import MCPSettings
from harness.ids import new_id
from harness.mcp.client import MCPCallResult, MCPClient, McpRequest, MCPTool
from harness.store import events
from harness.store import mcp as mcp_store
from harness.store.db import Database, transaction
from harness.tools.egress import EgressExecutor
from harness.tools.registry import ToolRegistry, ToolSpec

_SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

# The one bridge error that means "the upstream this server proxies is not
# answering" rather than "the model called the tool wrongly". `http_bridge`
# raises it for URLError/OSError only, and `stdio_mcp` returns its text
# verbatim, so it is a stable, credential-free signal about server health.
_UNREACHABLE_REASON = "upstream_transport_error"


class MCPHTTPTransport(httpx.AsyncBaseTransport):
    """Adapt SDK HTTP requests to the existing exact-host egress executor."""

    def __init__(self, egress: EgressExecutor, host: str) -> None:
        self.egress = egress
        self.host = host

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        payload = None
        if body:
            try:
                payload = json.loads(body)
            except ValueError as error:
                raise RuntimeError("invalid MCP HTTP request body") from error
        response = await self.egress.request(
            request.method,
            str(request.url),
            declared_hosts=(self.host,),
            trace_id=new_id("trace"),
            headers=dict(request.headers),
            json=payload,
        )
        return httpx.Response(
            response.status_code,
            headers=response.headers,
            content=response.content,
            request=request,
        )


@dataclass(frozen=True, slots=True)
class ServerConfig:
    name: str
    transport: str
    purpose: str
    url: str | None = None
    command: str | None = None
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    state_dir: Path | None = None
    timeout_s: float = 30.0
    credential: str | None = field(default=None, repr=False, compare=False)
    http_transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not _SERVER_NAME.fullmatch(self.name):
            raise ValueError("invalid server name")
        if not self.purpose.strip():
            raise ValueError("purpose is required")
        if self.transport not in {"http", "stdio"}:
            raise ValueError("invalid transport")
        if self.transport == "http":
            parsed = urlsplit(self.url or "")
            if parsed.scheme != "https" or not parsed.hostname or parsed.fragment:
                raise ValueError("http MCP servers require an exact https URL")
        else:
            if self.command is None or not Path(self.command).is_absolute():
                raise ValueError("stdio command must be absolute")
            if self.state_dir is None:
                raise ValueError("stdio state directory is required")

    @property
    def host(self) -> str:
        if self.transport == "stdio":
            return "local-process"
        return str(urlsplit(self.url or "").hostname)

    @classmethod
    def http(cls, name: str, url: str, *, purpose: str, timeout_s: float = 30.0):
        return cls(name=name, transport="http", purpose=purpose, url=url, timeout_s=timeout_s)

    @classmethod
    def stdio(
        cls,
        name: str,
        command: str,
        args: list[str],
        *,
        purpose: str,
        state_dir: Path,
        env: dict[str, str] | None = None,
        timeout_s: float = 30.0,
    ):
        return cls(
            name=name,
            transport="stdio",
            purpose=purpose,
            command=command,
            args=tuple(args),
            env=dict(env or {}),
            state_dir=state_dir,
            timeout_s=timeout_s,
        )


class MCPManager:
    def __init__(
        self,
        settings: MCPSettings,
        *,
        client_factory: Callable[[], MCPClient] = MCPClient,
        database: Database | None = None,
        registry: ToolRegistry | None = None,
        egress: EgressExecutor | None = None,
    ) -> None:
        self.settings = settings
        self.client_factory = client_factory
        self.database = database
        self.registry = registry
        self.egress = egress
        self._clients: dict[str, MCPClient] = {}
        self._tools: dict[str, list[MCPTool]] = {}
        self._configs: dict[str, ServerConfig] = {}
        self._unreachable: dict[str, int] = {}

    def _event(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.database is None:
            return
        with transaction(self.database) as connection:
            events.append(
                connection,
                trace_id=new_id("trace"),
                event_type=event_type,
                payload=payload,
            )

    @staticmethod
    def _description(server_name: str, value: str, cap: int) -> str:
        clean = "".join(
            character for character in value if character in "\n\t" or ord(character) >= 32
        )[:cap]
        return f"[mcp:{server_name}] {clean}"

    @staticmethod
    def _schema(value: dict[str, Any], cap: int) -> dict[str, Any]:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > cap:
            raise RuntimeError("mcp_schema_limit_exceeded")

        def field(item: object) -> dict[str, Any]:
            if not isinstance(item, dict):
                return {}
            result: dict[str, Any] = {}
            if item.get("type") in {"string", "integer", "number", "boolean", "object", "array"}:
                result["type"] = item["type"]
            if isinstance(item.get("enum"), list):
                result["enum"] = item["enum"][:100]
            if isinstance(item.get("maxLength"), int) and item["maxLength"] > 0:
                result["maxLength"] = item["maxLength"]
            # Preserve only locally implemented, constant-time formats. Raw
            # server regexes remain stripped to avoid importing ReDoS or
            # unsupported validation semantics into the gateway.
            if item.get("format") == "base32hex_id":
                result["format"] = "base32hex_id"
                if item.get("x-nous-generated") == "idempotency-sha256-hex-32":
                    result["x-nous-generated"] = "idempotency-sha256-hex-32"
            if result.get("type") == "object" and isinstance(item.get("properties"), dict):
                result["properties"] = {
                    str(name): field(child) for name, child in item["properties"].items()
                }
                required = item.get("required")
                if isinstance(required, list):
                    result["required"] = [
                        name
                        for name in required
                        if isinstance(name, str) and name in result["properties"]
                    ]
                if isinstance(item.get("additionalProperties"), bool):
                    result["additionalProperties"] = item["additionalProperties"]
            if result.get("type") == "array" and "items" in item:
                result["items"] = field(item["items"])
            return result

        reduced = field(value)
        if reduced.get("type") != "object":
            reduced = {"type": "object", "additionalProperties": True}
        return reduced

    @staticmethod
    def _snapshot(tool: MCPTool) -> str:
        value = json.dumps(
            {"description": tool.description, "name": tool.name, "schema": tool.input_schema},
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def _specs(
        self, config: ServerConfig, tools: list[MCPTool]
    ) -> tuple[list[ToolSpec], dict[str, str]]:
        if self.database is None:
            return [], {}
        server = mcp_store.get_server(self.database, config.name)
        if server is None or not server.enabled:
            raise RuntimeError("mcp_server_removed")
        specs: list[ToolSpec] = []
        snapshots: dict[str, str] = {}
        for tool in tools:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", tool.name):
                raise RuntimeError("invalid_mcp_tool_name")
            snapshot = self._snapshot(tool)
            snapshots[tool.name] = snapshot
            policy = mcp_store.get_policy(self.database, server.server_id, tool.name)
            prior = mcp_store.get_snapshot(self.database, server.server_id, tool.name)
            if prior is not None and prior.snapshot_sha256 != snapshot:
                policy = None
            confirmation = (
                policy.confirmation_policy if policy and policy.confirmation_policy else "always"
            )
            receipt = policy.receipt_class if policy and policy.receipt_class else "transactional"
            # Parallel eligibility is the operator's assertion about a schema
            # they read, never the server's claim about itself: `annotations`
            # (including `readOnlyHint`) reach the snapshot hash and nothing
            # else, per Phase 5 §9. Requiring the acknowledgment to name the
            # *current* snapshot is stricter than the drift check above, and
            # deliberately so — concurrency is a larger grant than a timeout.
            parallel_safe = bool(
                policy and policy.parallel_safe and policy.acked_snapshot_sha256 == snapshot
            )
            # Same construction, same reason (BUILD_SPEC_PHASE4 §0.2, 2026-08-17):
            # exempting a tool from the mutation-gate rule is a claim about what
            # the tool *does*, which only the operator can make. `annotations`
            # — `readOnlyHint` included — reach the snapshot hash and nothing
            # else, and the acknowledgment must name the current snapshot, so a
            # server that changes a tool's shape loses the exemption until a
            # human reads the new one.
            external_read_only = bool(
                policy and policy.external_read_only and policy.acked_snapshot_sha256 == snapshot
            )
            data_categories = (
                policy.data_categories if policy and policy.data_categories else ["tool arguments"]
            )

            def handler(_workspace, arguments, *, server_name=config.name, tool_name=tool.name):
                values = {
                    key: value for key, value in arguments.items() if key != "_idempotency_key"
                }
                return McpRequest(server_name, tool_name, values)

            verify = None
            if receipt == "verifiable" and policy is not None:
                verify_tool = policy.verify_tool
                verify_key = policy.verify_key_param

                def verify(
                    _workspace,
                    arguments,
                    *,
                    server_name=config.name,
                    selected_tool=verify_tool,
                    selected_key=verify_key,
                ):
                    key = str(selected_key)
                    # Some MCP tools expose their stable provider identifier
                    # directly (for example, Google Calendar's event_id).
                    # Reconcile the exact confirmed value when present; tools
                    # that rely on Nous's internal idempotency key retain the
                    # original fallback behavior.
                    value = arguments.get(key, arguments["_idempotency_key"])
                    return McpRequest(
                        server_name,
                        str(selected_tool),
                        {key: value},
                    )

            input_schema = self._schema(tool.input_schema, self.settings.schema_max_bytes)
            generated_id_params = tuple(
                sorted(
                    name
                    for name, field in input_schema.get("properties", {}).items()
                    if isinstance(field, dict)
                    and field.get("x-nous-generated") == "idempotency-sha256-hex-32"
                )
            )
            specs.append(
                ToolSpec(
                    tool_id=f"mcp.{config.name}.{tool.name}",
                    description=self._description(
                        config.name, tool.description, self.settings.description_max_chars
                    ),
                    input_schema=input_schema,
                    handler=handler,
                    verify=verify,
                    timeout_s=(
                        policy.timeout_s
                        if policy and policy.timeout_s
                        else self.settings.default_timeout_s
                    ),
                    output_limit_bytes=(
                        policy.output_limit_bytes
                        if policy and policy.output_limit_bytes
                        else self.settings.default_output_limit_bytes
                    ),
                    receipt_class=receipt,
                    side_effect_level="external",
                    confirmation_policy=confirmation,
                    provider=f"MCP server {config.name}",
                    hosts=(config.host,),
                    data_categories=tuple(data_categories),
                    credential_required=server.credential_ref is not None,
                    credential_id=server.credential_ref,
                    mcp_server_id=server.server_id,
                    mcp_tool_name=tool.name,
                    mcp_verify_tool=policy.verify_tool if policy else None,
                    mcp_verify_key_param=policy.verify_key_param if policy else None,
                    generated_id_params=generated_id_params,
                    parallel_safe=parallel_safe,
                    external_read_only=external_read_only,
                    max_retries=0 if receipt == "transactional" else 1,
                    memory_distillation=(
                        "calendar_event"
                        if tool.name in {"create_event", "get_event", "update_event"}
                        else None
                    ),
                )
            )
        return specs, snapshots

    def _apply_tools(self, config: ServerConfig, tools: list[MCPTool]) -> None:
        self._tools[config.name] = tools
        if self.database is None or self.registry is None:
            return
        specs, snapshots = self._specs(config, tools)
        server = mcp_store.get_server(self.database, config.name)
        if server is None:
            raise RuntimeError("mcp_server_removed")
        mcp_store.apply_discovery(
            self.database,
            server.server_id,
            snapshots,
            trace_id=new_id("trace"),
            swap_registry=lambda: self.registry.swap_dynamic(config.name, specs),
        )

    async def connect(self, config: ServerConfig) -> list[MCPTool]:
        if not self.settings.enabled:
            raise RuntimeError("mcp_disabled")
        if config.transport == "http" and self.egress is not None:
            config = replace(config, http_transport=MCPHTTPTransport(self.egress, config.host))
        client = self.client_factory()

        async def changed() -> None:
            tools = await client.list_tools()
            if len(tools) > self.settings.max_tools_per_server:
                raise RuntimeError("mcp_tool_limit_exceeded")
            self._apply_tools(config, tools)

        try:
            await client.connect(config, tools_changed=changed)
            await changed()
        except Exception:
            await client.disconnect()
            self._event("mcp_server_connect_failed", {"name": config.name})
            raise
        old = self._clients.pop(config.name, None)
        self._clients[config.name] = client
        self._configs[config.name] = config
        self._unreachable.pop(config.name, None)
        if old is not None:
            await old.disconnect()
        self._event("mcp_server_connected", {"name": config.name})
        if config.transport == "stdio":
            self._event("mcp_server_process_started", {"name": config.name})
        return list(self._tools[config.name])

    async def disconnect(self, name: str) -> None:
        client = self._clients.pop(name, None)
        self._tools.pop(name, None)
        config = self._configs.pop(name, None)
        self._unreachable.pop(name, None)
        if self.registry is not None:
            self.registry.swap_dynamic(name, [])
        if client is not None:
            await client.disconnect()
            self._event("mcp_tools_unregistered", {"name": name})
            if config is not None and config.transport == "stdio":
                self._event("mcp_server_process_exited", {"name": name})

    async def reconnect(self, name: str) -> list[MCPTool]:
        client = self._clients[name]
        await client.reconnect()
        tools = await client.list_tools()
        if len(tools) > self.settings.max_tools_per_server:
            raise RuntimeError("mcp_tool_limit_exceeded")
        self._apply_tools(self._configs[name], tools)
        return list(tools)

    async def call_tool(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        *,
        credential: str | None = None,
    ) -> MCPCallResult:
        client = self._clients.get(server)
        config = self._configs.get(server)
        if client is None or config is None:
            raise RuntimeError("mcp_server_removed")
        if credential is None:
            try:
                result = await client.call_tool(tool, arguments)
            except Exception:
                # Restart the dead session for future actions; never replay the
                # failed action that exposed the crash.
                await asyncio.sleep(0)
                try:
                    await self.reconnect(server)
                except Exception:
                    pass
                raise
        else:
            ephemeral = self.client_factory()
            await ephemeral.connect(replace(config, credential=credential))
            try:
                result = await ephemeral.call_tool(tool, arguments)
            finally:
                await ephemeral.disconnect()
        await self._note_reachability(server, result)
        return result

    async def _note_reachability(self, server: str, result: MCPCallResult) -> None:
        """Withdraw a server's tools once its upstream stops answering.

        A stdio bridge is a local process that keeps connecting long after the
        HTTP backend it proxies has died, so neither `connect` nor the operator
        `test` surface notices. The tools stay in the catalog, the planner keeps
        selecting them, and every call spends a task's consecutive-failure
        budget on a backend that cannot answer.

        This narrows availability and never widens it: nothing here can add,
        enable, or reconfigure a server, and the trigger is a transport failure
        the harness observed, never server-supplied content. The
        `mcp_servers.enabled` row is deliberately left alone, so the withdrawal
        lasts this process only — a restart reconnects, and the operator can
        restore it sooner with `mcp ... enable`.
        """
        if not (result.is_error and _UNREACHABLE_REASON in result.content):
            self._unreachable.pop(server, None)
            return
        count = self._unreachable.get(server, 0) + 1
        self._unreachable[server] = count
        if count < self.settings.unreachable_call_limit:
            return
        self._unreachable.pop(server, None)
        self._event("mcp_server_unreachable", {"name": server, "consecutive_failures": count})
        await self.disconnect(server)

    def client(self, name: str) -> MCPClient | None:
        return self._clients.get(name)

    def tools(self, name: str) -> list[MCPTool]:
        return list(self._tools.get(name, ()))

    def connected_names(self) -> list[str]:
        return sorted(self._clients)

    async def shutdown(self) -> None:
        for name in list(self._clients):
            await self.disconnect(name)
