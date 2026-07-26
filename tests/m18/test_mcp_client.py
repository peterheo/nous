from __future__ import annotations

import ast
import asyncio
import inspect
import json
from dataclasses import dataclass, replace
from pathlib import Path

import httpx
import pytest

from harness.config import MCPSettings, Settings
from harness.mcp.client import MCPCallResult, MCPClient, MCPProtocolError, MCPTool
from harness.mcp.manager import MCPManager, ServerConfig


@dataclass
class _Initialized:
    protocolVersion: str = "2025-11-25"  # noqa: N815 - SDK wire alias


@dataclass
class _Tools:
    tools: list[object]


@dataclass
class _Result:
    content: list[object]
    structuredContent: object | None = None  # noqa: N815 - SDK wire alias
    isError: bool = False  # noqa: N815 - SDK wire alias


class _Text:
    type = "text"

    def __init__(self, text: str) -> None:
        self.text = text


class _Image:
    type = "image"


class FakeSession:
    def __init__(self, *, protocol: str = "2025-11-25") -> None:
        self.protocol = protocol
        self.initialized = False
        self.closed = False
        self.changed = None
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.tools = [
            type(
                "Tool",
                (),
                {
                    "name": "echo",
                    "description": "Echo text",
                    "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}},
                    "annotations": {"readOnlyHint": True},
                },
            )()
        ]
        self.result = _Result([_Text("plain"), _Image()])

    async def initialize(self):
        self.initialized = True
        return _Initialized(self.protocol)

    async def list_tools(self):
        return _Tools(self.tools)

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return self.result

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
async def test_handshake_discovery_plain_and_structured_results():
    session = FakeSession()
    client = MCPClient(session_factory=lambda _config, _handler, _stderr: session)
    await client.connect(ServerConfig.http("demo", "https://mcp.example/mcp", purpose="test"))

    tools = await client.list_tools()
    assert tools == [
        MCPTool(
            name="echo",
            description="Echo text",
            input_schema={"type": "object", "properties": {"text": {"type": "string"}}},
            annotations={"readOnlyHint": True},
        )
    ]
    result = await client.call_tool("echo", {"text": "hi"})
    assert result == MCPCallResult(
        content="plain", structured_content=None, is_error=False, omitted_content=1
    )

    session.result = _Result([_Text("ignored")], structuredContent={"answer": 42})
    assert (await client.call_tool("echo", {})).structured_content == {"answer": 42}


@pytest.mark.asyncio
async def test_error_result_change_notification_and_reconnect():
    sessions = [FakeSession(), FakeSession()]
    changed = 0

    async def on_change():
        nonlocal changed
        changed += 1

    client = MCPClient(session_factory=lambda _config, handler, _stderr: sessions.pop(0))
    await client.connect(
        ServerConfig.http("demo", "https://mcp.example/mcp", purpose="test"),
        tools_changed=on_change,
    )
    client._session.result = _Result([_Text("bad")], isError=True)
    assert (await client.call_tool("echo", {})).is_error is True
    await client.notify_tools_changed()
    assert changed == 1
    await client.reconnect()
    assert client.connected is True


@pytest.mark.asyncio
async def test_protocol_mismatch_and_server_requests_are_refused():
    bad = MCPClient(session_factory=lambda _config, _handler, _stderr: FakeSession(protocol="1999"))
    with pytest.raises(MCPProtocolError):
        await bad.connect(ServerConfig.http("demo", "https://mcp.example/mcp", purpose="test"))

    client = MCPClient(session_factory=lambda _config, _handler, _stderr: FakeSession())
    await client.connect(ServerConfig.http("demo", "https://mcp.example/mcp", purpose="test"))
    await client.refuse_server_request("sampling")
    with pytest.raises(MCPProtocolError, match="unsupported_server_request"):
        await client.call_tool("echo", {})


@pytest.mark.asyncio
async def test_stdio_configuration_is_absolute_no_shell_clean_env_and_capped_stderr(tmp_path):
    captured = {}

    def factory(config, _handler, stderr):
        captured["config"] = config
        stderr.write("x" * 200)
        return FakeSession()

    config = ServerConfig.stdio(
        "local",
        "/usr/bin/python3",
        ["server.py"],
        env={"SAFE": "yes"},
        purpose="local test",
        state_dir=tmp_path,
    )
    client = MCPClient(session_factory=factory, stderr_limit_bytes=32)
    await client.connect(config)
    assert captured["config"].command == "/usr/bin/python3"
    assert captured["config"].args == ("server.py",)
    assert captured["config"].env == {"SAFE": "yes"}
    assert client.stderr_text == "x" * 32
    assert "shell" not in inspect.signature(client._open_sdk_session).parameters

    with pytest.raises(ValueError, match="absolute"):
        ServerConfig.stdio("bad", "python", [], purpose="bad", state_dir=tmp_path)


@pytest.mark.asyncio
async def test_manager_connect_change_reconnect_and_shutdown(tmp_path):
    made: list[MCPClient] = []

    def client_factory():
        value = MCPClient(session_factory=lambda _config, _handler, _stderr: FakeSession())
        made.append(value)
        return value

    manager = MCPManager(MCPSettings(enabled=True), client_factory=client_factory)
    config = ServerConfig.stdio(
        "demo", "/usr/bin/python3", ["fake.py"], purpose="test", state_dir=tmp_path
    )
    tools = await manager.connect(config)
    assert [tool.name for tool in tools] == ["echo"]
    await made[0].notify_tools_changed()
    assert manager.tools("demo")[0].name == "echo"
    await manager.reconnect("demo")
    await manager.shutdown()
    assert manager.connected_names() == []


def test_mcp_defaults_ship_disabled_and_sdk_import_boundaries():
    assert Settings().mcp == MCPSettings()
    assert Settings().mcp.enabled is False
    root = Path(__file__).parents[2]
    offenders: dict[str, list[str]] = {
        "mcp": [],
        "langgraph": [],
        "langchain_core": [],
    }
    for path in (root / "harness").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for package, allowed_directory in (
            ("mcp", "harness/mcp/"),
            ("langgraph", "harness/agent/"),
            ("langchain_core", "harness/agent/"),
        ):
            imports_sdk = any(
                (
                    isinstance(node, ast.Import)
                    and any(
                        name.name == package or name.name.startswith(f"{package}.")
                        for name in node.names
                    )
                )
                or (
                    isinstance(node, ast.ImportFrom)
                    and (node.module == package or str(node.module).startswith(f"{package}."))
                )
                for node in ast.walk(tree)
            )
            if imports_sdk and allowed_directory not in path.as_posix():
                offenders[package].append(path.relative_to(root).as_posix())
    assert offenders == {"mcp": [], "langgraph": [], "langchain_core": []}


@pytest.mark.asyncio
@pytest.mark.parametrize("framing", ["json", "sse"])
async def test_official_sdk_parses_plain_json_and_sse_streamable_http(framing):
    def handler(request: httpx.Request) -> httpx.Response:
        message = json.loads(request.content)
        if "id" not in message:
            return httpx.Response(202, request=request)
        method = message["method"]
        if method == "initialize":
            result = {
                "protocolVersion": "2025-11-25",
                "capabilities": {"tools": {"listChanged": True}},
                "serverInfo": {"name": "nous-test-http", "version": "1"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echo",
                        "inputSchema": {"type": "object"},
                    }
                ]
            }
        else:
            result = {"content": [{"type": "text", "text": "through-sdk"}], "isError": False}
        response = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        if framing == "sse":
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text=f"event: message\ndata: {json.dumps(response)}\n\n",
                request=request,
            )
        return httpx.Response(200, json=response, request=request)

    config = replace(
        ServerConfig.http("demo", "https://mcp.example/mcp", purpose="test"),
        http_transport=httpx.MockTransport(handler),
    )
    client = MCPClient()
    await client.connect(config)
    assert [tool.name for tool in await client.list_tools()] == ["echo"]
    assert (await client.call_tool("echo", {})).content == "through-sdk"
    await client.disconnect()


@pytest.mark.asyncio
async def test_official_sdk_spawns_clean_stdio_and_waits_for_shutdown(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", "/must-not-inherit")
    fake = Path(__file__).parents[1] / "fixtures" / "fake_mcp_stdio.py"
    # A nested, not-yet-existing state_dir: a fresh server's first enable
    # must create its harness-owned working directory before the spawn
    # (regression: the first real registration failed FileNotFoundError).
    state_dir = tmp_path / "mcp" / "local"
    config = ServerConfig.stdio(
        "local",
        str(Path(__import__("sys").executable).resolve()),
        [str(fake.resolve())],
        env={"SAFE": "operator-value"},
        purpose="stdio lifecycle test",
        state_dir=state_dir,
    )
    client = MCPClient()
    await client.connect(config)
    result = json.loads((await client.call_tool("environment", {})).content)
    assert result == {"home": "", "safe": "operator-value", "cwd": str(state_dir)}
    await client.disconnect()
    assert (state_dir / "stdio-stopped").read_text(encoding="utf-8") == "stopped"


@pytest.mark.asyncio
async def test_sdk_session_survives_cross_task_lifecycle(tmp_path, monkeypatch):
    """Connect on one task, reconnect and tear down from others: the SDK's
    anyio cancel scopes must unwind in the task that entered them (regression:
    the first production enable→test sequence raised 'Attempted to exit a
    cancel scope that isn't the current tasks's current cancel scope')."""
    monkeypatch.setenv("HOME", "/must-not-inherit")
    fake = Path(__file__).parents[1] / "fixtures" / "fake_mcp_stdio.py"

    def config(name: str) -> ServerConfig:
        return ServerConfig.stdio(
            name,
            str(Path(__import__("sys").executable).resolve()),
            [str(fake.resolve())],
            env={"SAFE": "operator-value"},
            purpose="cross-task lifecycle test",
            state_dir=tmp_path / name,
        )

    client = MCPClient()
    await asyncio.get_running_loop().create_task(client.connect(config("first")))
    assert client.connected

    # Reconnect from a second task (the /test and policy-refresh shape).
    await asyncio.get_running_loop().create_task(client.connect(config("second")))
    tools = await client.list_tools()
    assert [tool.name for tool in tools] == ["environment"]

    # Tear down from a third task (the disable/removal shape).
    await asyncio.get_running_loop().create_task(client.disconnect())
    assert not client.connected
    assert (tmp_path / "second" / "stdio-stopped").read_text(encoding="utf-8") == "stopped"
