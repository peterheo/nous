"""Regression: a dead MCP backend must stop being advertised as a tool.

task_380154df (2026-07-27) spent two of its three consecutive-failure strikes
calling `mcp.firecrawl.scrape` against a backend whose containers had been
OOM-dead (exit 137) for five days. `mcp_servers.enabled` was still 1, so the
tool stayed in the catalog and `plan._FETCH_FALLBACK_TOOLS` kept auto-injecting
it beside every `web_fetch` step.

The blind spot is that a stdio bridge is a local process: it connects fine while
the HTTP backend it proxies is dead, so `connect` — and therefore both the
operator `enable` and `test` surfaces — report success against a corpse. Only a
`tools/call` reveals it, as `upstream_transport_error`.
"""

from __future__ import annotations

import pytest

from harness.config import MCPSettings
from harness.mcp.client import MCPCallResult, MCPTool
from harness.mcp.manager import MCPManager, ServerConfig
from harness.store import db, events
from harness.store import mcp as mcp_store
from harness.tools.builtin import build_registry

UNREACHABLE = MCPCallResult("upstream_transport_error", None, True)
BAD_ARGUMENT = MCPCallResult("invalid_argument:url", None, True)
FINE = MCPCallResult("ok", None, False)


class ScriptedClient:
    """An MCP client whose `call_tool` replays a fixed list of results."""

    def __init__(self, results):
        self.results = list(results)
        self.calls = 0

    async def connect(self, _config, *, tools_changed=None):
        return None

    async def disconnect(self):
        return None

    async def reconnect(self):
        return None

    async def list_tools(self):
        return [
            MCPTool(
                name="scrape",
                description="Scrape a page",
                input_schema={
                    "type": "object",
                    "properties": {"url": {"type": "string"}},
                    "additionalProperties": False,
                },
                annotations={"readOnlyHint": True},
            )
        ]

    async def call_tool(self, _name, _arguments):
        self.calls += 1
        return self.results[min(self.calls, len(self.results)) - 1]


async def _manager(tmp_path, results, *, limit=2):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    server = mcp_store.add_server(
        database,
        name="firecrawl",
        transport="stdio",
        command="/usr/bin/python3",
        args=["bridge.py"],
        purpose="regression test",
        trace_id="trace_test",
    )
    mcp_store.set_enabled(database, server.server_id, True, trace_id="trace_test")
    registry = build_registry()
    client = ScriptedClient(results)
    manager = MCPManager(
        MCPSettings(enabled=True, unreachable_call_limit=limit),
        database=database,
        registry=registry,
        client_factory=lambda: client,
    )
    await manager.connect(
        ServerConfig.stdio(
            "firecrawl",
            command="/usr/bin/python3",
            args=["bridge.py"],
            purpose="regression test",
            state_dir=tmp_path,
        )
    )
    return database, registry, manager, server


def _event_types(database):
    return [event.type for event in events.list_events(database)]


@pytest.mark.asyncio
async def test_repeated_unreachable_upstream_withdraws_the_tools(tmp_path):
    database, registry, manager, _ = await _manager(tmp_path, [UNREACHABLE])
    assert registry.get("mcp.firecrawl.scrape") is not None

    await manager.call_tool("firecrawl", "scrape", {"url": "https://example.test"})
    # One failure is not yet a dead backend.
    assert registry.get("mcp.firecrawl.scrape") is not None

    await manager.call_tool("firecrawl", "scrape", {"url": "https://example.test"})
    assert registry.get("mcp.firecrawl.scrape") is None
    assert "mcp_server_unreachable" in _event_types(database)


@pytest.mark.asyncio
async def test_withdrawal_leaves_the_operator_row_enabled(tmp_path):
    """The breaker is process-local, so a restart reconnects without operator action."""
    database, _, manager, server = await _manager(tmp_path, [UNREACHABLE])
    for _ in range(2):
        await manager.call_tool("firecrawl", "scrape", {"url": "https://example.test"})
    assert mcp_store.get_server(database, server.server_id).enabled is True


@pytest.mark.asyncio
async def test_a_success_between_failures_resets_the_count(tmp_path):
    _, registry, manager, _ = await _manager(tmp_path, [UNREACHABLE, FINE, UNREACHABLE])
    for _ in range(3):
        await manager.call_tool("firecrawl", "scrape", {"url": "https://example.test"})
    # Failures were not consecutive, so the server keeps its tools.
    assert registry.get("mcp.firecrawl.scrape") is not None


@pytest.mark.asyncio
async def test_model_caused_errors_never_withdraw_a_healthy_server(tmp_path):
    """A tool the model calls wrongly is not a server-health signal."""
    _, registry, manager, _ = await _manager(tmp_path, [BAD_ARGUMENT])
    for _ in range(5):
        await manager.call_tool("firecrawl", "scrape", {"url": "https://example.test"})
    assert registry.get("mcp.firecrawl.scrape") is not None


@pytest.mark.asyncio
async def test_calls_after_withdrawal_are_refused_rather_than_retried(tmp_path):
    _, _, manager, _ = await _manager(tmp_path, [UNREACHABLE])
    for _ in range(2):
        await manager.call_tool("firecrawl", "scrape", {"url": "https://example.test"})
    with pytest.raises(RuntimeError, match="mcp_server_removed"):
        await manager.call_tool("firecrawl", "scrape", {"url": "https://example.test"})
