"""Lifecycle manager for operator-ratified MCP server sessions."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from harness.config import MCPSettings
from harness.mcp.client import MCPClient, MCPTool

_SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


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
    ) -> None:
        self.settings = settings
        self.client_factory = client_factory
        self._clients: dict[str, MCPClient] = {}
        self._tools: dict[str, list[MCPTool]] = {}

    async def connect(self, config: ServerConfig) -> list[MCPTool]:
        if not self.settings.enabled:
            raise RuntimeError("mcp_disabled")
        client = self.client_factory()

        async def changed() -> None:
            tools = await client.list_tools()
            if len(tools) > self.settings.max_tools_per_server:
                raise RuntimeError("mcp_tool_limit_exceeded")
            self._tools[config.name] = tools

        await client.connect(config, tools_changed=changed)
        await changed()
        old = self._clients.pop(config.name, None)
        self._clients[config.name] = client
        if old is not None:
            await old.disconnect()
        return list(self._tools[config.name])

    async def disconnect(self, name: str) -> None:
        client = self._clients.pop(name, None)
        self._tools.pop(name, None)
        if client is not None:
            await client.disconnect()

    async def reconnect(self, name: str) -> list[MCPTool]:
        client = self._clients[name]
        await client.reconnect()
        tools = await client.list_tools()
        if len(tools) > self.settings.max_tools_per_server:
            raise RuntimeError("mcp_tool_limit_exceeded")
        self._tools[name] = tools
        return list(tools)

    def client(self, name: str) -> MCPClient | None:
        return self._clients.get(name)

    def tools(self, name: str) -> list[MCPTool]:
        return list(self._tools.get(name, ()))

    def connected_names(self) -> list[str]:
        return sorted(self._clients)

    async def shutdown(self) -> None:
        for name in list(self._clients):
            await self.disconnect(name)
