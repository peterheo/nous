"""One deny-biased MCP client session backed by the official SDK."""

from __future__ import annotations

import asyncio
import inspect
import os
import threading
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import DEFAULT_INHERITED_ENV_VARS, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.version import SUPPORTED_PROTOCOL_VERSIONS

from harness.memory import secrets


class MCPProtocolError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class MCPTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    annotations: dict[str, Any]


@dataclass(frozen=True, slots=True)
class MCPCallResult:
    content: str
    structured_content: Any
    is_error: bool
    omitted_content: int = 0


@dataclass(frozen=True, slots=True)
class McpRequest:
    server: str
    tool: str
    arguments: dict[str, Any]


class CappedStderr:
    """Text sink that never retains secrets and never grows beyond its cap."""

    def __init__(self, limit_bytes: int) -> None:
        self.limit_bytes = limit_bytes
        self._read_fd, self._write_fd = os.pipe()
        self._value = bytearray()
        self._lock = threading.Lock()
        self._updated = threading.Event()
        self._closed = False
        self._reader = threading.Thread(target=self._drain, daemon=True)
        self._reader.start()

    def _drain(self) -> None:
        try:
            while chunk := os.read(self._read_fd, 4096):
                with self._lock:
                    remaining = self.limit_bytes - len(self._value)
                    if remaining > 0:
                        self._value.extend(chunk[:remaining])
                self._updated.set()
        finally:
            os.close(self._read_fd)

    def writable(self) -> bool:
        return True

    def write(self, value: str) -> int:
        os.write(self._write_fd, value.encode("utf-8"))
        return len(value)

    def fileno(self) -> int:
        return self._write_fd

    def getvalue(self) -> str:
        self._updated.wait(0.05)
        with self._lock:
            value = bytes(self._value).decode("utf-8", errors="replace")
        return "[REDACTED]" if secrets.check(value) is not None else value

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        os.close(self._write_fd)
        self._reader.join(timeout=1.0)


SessionFactory = Callable[[Any, Callable[[Any], Awaitable[None]], CappedStderr], Any]


class MCPClient:
    def __init__(
        self,
        *,
        session_factory: SessionFactory | None = None,
        stderr_limit_bytes: int = 32_768,
    ) -> None:
        self._session_factory = session_factory
        self._stderr_limit_bytes = stderr_limit_bytes
        self._stderr = CappedStderr(stderr_limit_bytes)
        self._runner: asyncio.Task[None] | None = None
        self._runner_shutdown: asyncio.Event | None = None
        self._session: Any = None
        self._config: Any = None
        self._tools_changed: Callable[[], Awaitable[None]] | None = None
        self._unsupported_request: str | None = None

    @property
    def connected(self) -> bool:
        return self._session is not None

    @property
    def stderr_text(self) -> str:
        return self._stderr.getvalue()

    async def _message_handler(self, message: Any) -> None:
        root = getattr(message, "root", None)
        if root is None:
            request = getattr(message, "request", None)
            root = getattr(request, "root", None)
        name = type(root).__name__
        if name == "ToolListChangedNotification":
            await self.notify_tools_changed()
        elif name in {"CreateMessageRequest", "ElicitRequest", "ListRootsRequest"}:
            await self.refuse_server_request(name)

    async def _open_sdk_session(self, config: Any, message_handler: Any, stderr: CappedStderr):
        # The SDK transports hold anyio cancel scopes that MUST be entered
        # and exited by the same asyncio task. Lifecycle requests arrive on
        # different request tasks (enable connects, a later test/policy/
        # disable tears down), so a dedicated owner task holds the exit
        # stack for the session's whole life and unwinds it in place.
        loop = asyncio.get_running_loop()
        ready: asyncio.Future[Any] = loop.create_future()
        shutdown = asyncio.Event()

        async def run() -> None:
            try:
                async with AsyncExitStack() as stack:
                    if config.transport == "http":
                        headers = (
                            {"Authorization": f"Bearer {config.credential}"}
                            if config.credential
                            else None
                        )
                        http_client = await stack.enter_async_context(
                            httpx.AsyncClient(
                                headers=headers,
                                transport=config.http_transport,
                                follow_redirects=False,
                                timeout=config.timeout_s,
                            )
                        )
                        read, write, _session_id = await stack.enter_async_context(
                            streamable_http_client(config.url, http_client=http_client)
                        )
                    else:
                        clean_env = {key: "" for key in DEFAULT_INHERITED_ENV_VARS}
                        clean_env.update(config.env)
                        if config.credential:
                            clean_env["MCP_CREDENTIAL"] = config.credential
                        # The per-server working directory is harness-owned
                        # state; spawning with a cwd that does not exist yet
                        # fails, so a fresh server's first enable creates it.
                        Path(config.state_dir).mkdir(parents=True, exist_ok=True)
                        params = StdioServerParameters(
                            command=config.command,
                            args=list(config.args),
                            env=clean_env,
                            cwd=config.state_dir,
                        )
                        read, write = await stack.enter_async_context(
                            stdio_client(params, errlog=stderr)
                        )
                    session = await stack.enter_async_context(
                        ClientSession(
                            read,
                            write,
                            read_timeout_seconds=timedelta(seconds=config.timeout_s),
                            message_handler=message_handler,
                        )
                    )
                    ready.set_result(session)
                    await shutdown.wait()
            except BaseException as error:
                if not ready.done():
                    ready.set_exception(error)
                    return
                raise

        self._runner = asyncio.create_task(run())
        self._runner_shutdown = shutdown
        try:
            return await ready
        except BaseException:
            self._runner = None
            self._runner_shutdown = None
            raise

    async def connect(
        self,
        config: Any,
        *,
        tools_changed: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        await self.disconnect()
        self._stderr = CappedStderr(self._stderr_limit_bytes)
        self._config = config
        self._tools_changed = tools_changed
        if self._session_factory is None:
            session = await self._open_sdk_session(config, self._message_handler, self._stderr)
        else:
            session = self._session_factory(config, self._message_handler, self._stderr)
            if inspect.isawaitable(session):
                session = await session
        try:
            initialized = await session.initialize()
            protocol = str(initialized.protocolVersion)
            if protocol not in SUPPORTED_PROTOCOL_VERSIONS:
                raise MCPProtocolError(f"unsupported_protocol_version:{protocol}")
        except BaseException:
            await self._stop_runner()
            self._stderr.close()
            raise
        self._session = session

    async def _stop_runner(self) -> None:
        runner, self._runner = self._runner, None
        shutdown, self._runner_shutdown = self._runner_shutdown, None
        if runner is None:
            return
        if shutdown is not None:
            shutdown.set()
        with suppress(Exception):
            await runner

    async def disconnect(self) -> None:
        session, self._session = self._session, None
        if self._runner is not None:
            await self._stop_runner()
        elif session is not None and hasattr(session, "aclose"):
            await session.aclose()
        self._stderr.close()

    async def reconnect(self) -> None:
        if self._config is None:
            raise MCPProtocolError("not_configured")
        await self.connect(self._config, tools_changed=self._tools_changed)

    async def list_tools(self) -> list[MCPTool]:
        if self._session is None:
            raise MCPProtocolError("not_connected")
        response = await self._session.list_tools()
        values: list[MCPTool] = []
        for tool in response.tools:
            annotations = getattr(tool, "annotations", None)
            if hasattr(annotations, "model_dump"):
                annotations = annotations.model_dump(by_alias=True, exclude_none=True)
            values.append(
                MCPTool(
                    name=str(tool.name),
                    description=str(tool.description or ""),
                    input_schema=dict(tool.inputSchema or {"type": "object"}),
                    annotations=dict(annotations or {}),
                )
            )
        return values

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> MCPCallResult:
        if self._session is None:
            raise MCPProtocolError("not_connected")
        if self._unsupported_request is not None:
            request, self._unsupported_request = self._unsupported_request, None
            raise MCPProtocolError(f"unsupported_server_request:{request}")
        try:
            result = await self._session.call_tool(name, arguments)
        except Exception as error:
            raise MCPProtocolError("mcp_error") from error
        if self._unsupported_request is not None:
            request, self._unsupported_request = self._unsupported_request, None
            raise MCPProtocolError(f"unsupported_server_request:{request}")
        structured = getattr(result, "structuredContent", None)
        texts: list[str] = []
        omitted = 0
        for block in result.content or []:
            if getattr(block, "type", None) == "text" and isinstance(
                getattr(block, "text", None), str
            ):
                texts.append(block.text)
            else:
                omitted += 1
        return MCPCallResult(
            content="\n".join(texts),
            structured_content=structured,
            is_error=bool(result.isError),
            omitted_content=omitted,
        )

    async def notify_tools_changed(self) -> None:
        if self._tools_changed is not None:
            await self._tools_changed()

    async def refuse_server_request(self, request_type: str) -> None:
        self._unsupported_request = request_type
