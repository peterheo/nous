"""Offline spawn tests for the narrow Firecrawl and Exa stdio MCP bridges."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from harness.mcp.client import MCPClient
from harness.mcp.manager import ServerConfig

ROOT = Path(__file__).resolve().parents[2]
SERVERS = {
    "firecrawl": ROOT / "servers" / "firecrawl_bridge.py",
    "exa": ROOT / "servers" / "exa_bridge.py",
}
SHARED_MODULES = (
    ROOT / "servers" / "http_bridge.py",
    ROOT / "servers" / "stdio_mcp.py",
)
SECRET = "exa-secret-value-that-must-never-be-echoed"


class VendorFixture:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responses: dict[str, tuple[int, dict[str, Any]]] = {}

    @contextmanager
    def serve(self) -> Iterator[str]:
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - stdlib callback name
                length = int(self.headers.get("content-length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                fixture.requests.append(
                    {
                        "path": self.path,
                        "headers": {key.lower(): value for key, value in self.headers.items()},
                        "body": body,
                    }
                )
                status, payload = fixture.responses[self.path]
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, _format: str, *_args: object) -> None:
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(
            target=lambda: server.serve_forever(poll_interval=0.01), daemon=True
        )
        thread.start()
        try:
            host, port = server.server_address
            yield f"http://{host}:{port}"
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()


class BridgeProcess:
    def __init__(
        self,
        bridge: str,
        base: str,
        *,
        cwd: Path,
        credential: str | None = None,
    ) -> None:
        env = {"MCP_CREDENTIAL": credential} if credential is not None else {}
        self.process = subprocess.Popen(
            [sys.executable, str(SERVERS[bridge]), "--base", base],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
            env=env,
        )
        self._next_id = 0

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        assert self.process.stdin is not None and self.process.stdout is not None
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        assert line, self.stderr()
        return json.loads(line)

    def notify(self, method: str) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.process.stdin.flush()

    def send_raw(self, value: str) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(value + "\n")
        self.process.stdin.flush()

    def stderr(self) -> str:
        if self.process.poll() is None:
            return ""
        assert self.process.stderr is not None
        return self.process.stderr.read()

    def close(self) -> int:
        if self.process.stdin is not None and not self.process.stdin.closed:
            self.process.stdin.close()
        self.process.wait(timeout=5)
        return self.process.returncode


def _call(server: BridgeProcess, tool: str, arguments: dict[str, Any]) -> tuple[dict, str]:
    response = server.request("tools/call", {"name": tool, "arguments": arguments})
    result = response["result"]
    text = result["content"][0]["text"]
    return result, text


@pytest.mark.parametrize(
    ("bridge", "expected"),
    [
        ("firecrawl", {"scrape", "search"}),
        ("exa", {"search", "get_contents"}),
    ],
)
def test_handshake_and_narrow_tool_catalog(tmp_path, bridge, expected):
    vendor = VendorFixture()
    with vendor.serve() as base:
        server = BridgeProcess(bridge, base, cwd=tmp_path)
        try:
            initialized = server.request("initialize", {"protocolVersion": "2025-11-25"})
            assert initialized["result"]["protocolVersion"] == "2025-11-25"
            assert initialized["result"]["serverInfo"]["name"] == f"nous-{bridge}-bridge"
            server.notify("notifications/initialized")
            tools = server.request("tools/list")["result"]["tools"]
            assert {tool["name"] for tool in tools} == expected
            assert all(tool["inputSchema"]["additionalProperties"] is False for tool in tools)
            assert all(tool["annotations"]["readOnlyHint"] is True for tool in tools)
        finally:
            assert server.close() == 0


def test_firecrawl_calls_only_scrape_and_search_with_capped_observations(tmp_path):
    vendor = VendorFixture()
    vendor.responses = {
        "/v1/scrape": (
            200,
            {
                "success": True,
                "data": {
                    "markdown": "A" * 220_000,
                    "metadata": {"title": "Rendered title", "sourceURL": "https://page.test"},
                },
            },
        ),
        "/v1/search": (
            200,
            {
                "success": True,
                "data": [
                    {
                        "title": "Result",
                        "url": "https://result.test",
                        "description": "Useful snippet",
                        "markdown": "must be dropped",
                        "html": "must be dropped",
                    }
                ],
            },
        ),
    }
    with vendor.serve() as base:
        server = BridgeProcess("firecrawl", base, cwd=tmp_path)
        try:
            server.request("initialize")
            result, text = _call(server, "scrape", {"url": "https://page.test"})
            assert result["isError"] is False
            assert len(text.encode("utf-8")) <= 200_000
            scraped = json.loads(text)
            assert scraped["title"] == "Rendered title"
            assert scraped["url"] == "https://page.test"
            assert scraped["truncated"] is True
            assert result["structuredContent"] == scraped

            result, text = _call(server, "search", {"query": "bounded MCP", "limit": 3})
            assert result["isError"] is False
            assert json.loads(text) == {
                "results": [
                    {
                        "description": "Useful snippet",
                        "title": "Result",
                        "url": "https://result.test",
                    }
                ]
            }
            # Search results ship as structuredContent too, so the gateway's
            # per-result redaction can drop one dirty item instead of losing
            # the whole observation to a single high-entropy URL.
            assert result["structuredContent"] == json.loads(text)
        finally:
            assert server.close() == 0

    assert vendor.requests[0]["path"] == "/v1/scrape"
    assert vendor.requests[0]["body"] == {
        "url": "https://page.test",
        "formats": ["markdown"],
    }
    assert vendor.requests[1]["path"] == "/v1/search"
    assert vendor.requests[1]["body"] == {"query": "bounded MCP", "limit": 3}


def test_exa_calls_search_and_contents_with_key_header_and_cap(tmp_path):
    vendor = VendorFixture()
    vendor.responses = {
        "/search": (
            200,
            {
                "results": [
                    {
                        "id": "https://result.test",
                        "title": "Semantic result",
                        "url": "https://result.test",
                        "author": "Example",
                        "publishedDate": "2026-07-19",
                        "score": 0.9,
                        "text": "must be dropped",
                    }
                ]
            },
        ),
        "/contents": (
            200,
            {
                "results": [
                    {
                        "title": "Content title",
                        "url": "https://result.test",
                        "publishedDate": "2026-07-27",
                        "text": "B" * 220_000,
                    }
                ]
            },
        ),
    }
    with vendor.serve() as base:
        server = BridgeProcess("exa", base, cwd=tmp_path, credential=SECRET)
        try:
            server.request("initialize")
            result, text = _call(server, "search", {"query": "semantic MCP", "num_results": 4})
            assert result["isError"] is False
            assert json.loads(text) == {
                "results": [
                    {
                        "author": "Example",
                        "published_date": "2026-07-19",
                        "score": 0.9,
                        "title": "Semantic result",
                        "url": "https://result.test",
                    }
                ]
            }
            assert result["structuredContent"] == json.loads(text)

            result, text = _call(server, "get_contents", {"url": "https://result.test"})
            assert result["isError"] is False
            assert len(text.encode("utf-8")) <= 200_000
            contents = json.loads(text)
            assert contents["results"][0]["title"] == "Content title"
            # Freshness has to be visible to the reader, not just requested
            # upstream (task_e3d5d58e, 2026-07-27).
            assert contents["results"][0]["published_date"] == "2026-07-27"
            assert contents["truncated"] is True
            assert result["structuredContent"] == contents
        finally:
            assert server.close() == 0

    assert vendor.requests[0]["path"] == "/search"
    assert vendor.requests[0]["headers"]["x-api-key"] == SECRET
    assert vendor.requests[0]["body"] == {
        "query": "semantic MCP",
        "numResults": 4,
        "contents": {"text": False},
    }
    assert vendor.requests[1]["path"] == "/contents"
    # maxAgeHours=0 fetches the page now. Without it the endpoint serves Exa's
    # stored crawl, which returned a three-month-old AccuWeather page for a
    # "weather tomorrow" task and was reported to the user as current
    # (task_e3d5d58e / task_380154df, 2026-07-27).
    assert vendor.requests[1]["body"] == {
        "ids": ["https://result.test"],
        "text": True,
        "maxAgeHours": 0,
    }


@pytest.mark.parametrize("bridge", ["firecrawl", "exa"])
def test_credentials_never_echo_and_upstream_errors_are_opaque(tmp_path, bridge):
    vendor = VendorFixture()
    path = "/v1/scrape" if bridge == "firecrawl" else "/search"
    vendor.responses[path] = (401, {"error": f"bad credential {SECRET}"})
    arguments = (
        {"url": "https://page.test"}
        if bridge == "firecrawl"
        else {"query": "test", "num_results": 1}
    )
    with vendor.serve() as base:
        server = BridgeProcess(bridge, base, cwd=tmp_path, credential=SECRET)
        try:
            server.request("initialize")
            result, text = _call(server, "scrape" if bridge == "firecrawl" else "search", arguments)
            assert result["isError"] is True
            assert "upstream_http_error:401" in text
            assert SECRET not in text
        finally:
            assert server.close() == 0
        assert SECRET not in server.stderr()


@pytest.mark.parametrize("bridge", ["firecrawl", "exa"])
def test_credentials_are_redacted_from_successful_upstream_content(tmp_path, bridge):
    vendor = VendorFixture()
    if bridge == "firecrawl":
        path = "/v1/scrape"
        vendor.responses[path] = (
            200,
            {
                "success": True,
                "data": {"markdown": f"page accidentally contained {SECRET}", "metadata": {}},
            },
        )
        tool, arguments = "scrape", {"url": "https://page.test"}
    else:
        path = "/search"
        vendor.responses[path] = (
            200,
            {"results": [{"title": f"result accidentally contained {SECRET}"}]},
        )
        tool, arguments = "search", {"query": "test", "num_results": 1}

    with vendor.serve() as base:
        server = BridgeProcess(bridge, base, cwd=tmp_path, credential=SECRET)
        try:
            server.request("initialize")
            result, text = _call(server, tool, arguments)
            assert result["isError"] is False
            assert SECRET not in text
            assert "[REDACTED]" in text
        finally:
            assert server.close() == 0

    header = "authorization" if bridge == "firecrawl" else "x-api-key"
    expected = f"Bearer {SECRET}" if bridge == "firecrawl" else SECRET
    assert vendor.requests[0]["headers"][header] == expected


@pytest.mark.parametrize("bridge", ["firecrawl", "exa"])
def test_protocol_input_robustness_and_no_writes(tmp_path, bridge):
    vendor = VendorFixture()
    with vendor.serve() as base:
        before = set(tmp_path.iterdir())
        server = BridgeProcess(bridge, base, cwd=tmp_path)
        try:
            server.send_raw("not json")
            server.notify("notifications/whatever")
            assert server.request("ping")["result"] == {}
            assert server.request("no/such/method")["error"]["code"] == -32601
            unknown, _text = _call(server, "not_a_tool", {})
            assert unknown["isError"] is True

            bounded = "search"
            key = "limit" if bridge == "firecrawl" else "num_results"
            invalid, _text = _call(server, bounded, {"query": "test", key: 11})
            assert invalid["isError"] is True
            if bridge == "firecrawl":
                private, _text = _call(server, "scrape", {"url": "http://127.0.0.1:8321/health"})
                assert private["isError"] is True
            assert vendor.requests == []
        finally:
            assert server.close() == 0
        assert set(tmp_path.iterdir()) == before


def test_bridge_import_allowlist_and_no_dependency_change():
    allowed = {
        "__future__",
        "argparse",
        "http_bridge",
        "ipaddress",
        "json",
        "os",
        "stdio_mcp",
        "sys",
        "typing",
        "urllib",
    }
    # The shared runtime and HTTP utility are scanned alongside the bridges:
    # they run inside the same stdlib-only process, so a dependency added
    # there would escape a scan that covered only the provider adapters.
    for path in (*SERVERS.values(), *SHARED_MODULES):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = {
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        } | {
            str(node.module).split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        }
        assert imported <= allowed
        assert "subprocess" not in source
        assert "pathlib" not in source
        assert ".write_text(" not in source
        assert ".write_bytes(" not in source
        assert not any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "open"
            for node in ast.walk(tree)
        )

    dependencies = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "firecrawl" not in dependencies.lower()
    assert "exa" not in dependencies.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("bridge", ["firecrawl", "exa"])
async def test_actual_nous_mcp_client_spawns_discovers_and_calls_bridge(tmp_path, bridge):
    vendor = VendorFixture()
    if bridge == "firecrawl":
        vendor.responses["/v1/scrape"] = (
            200,
            {
                "success": True,
                "data": {"markdown": "Rendered", "metadata": {"title": "Page"}},
            },
        )
        tool, arguments, expected = "scrape", {"url": "https://page.test"}, {"scrape", "search"}
    else:
        vendor.responses["/search"] = (
            200,
            {"results": [{"title": "Result", "url": "https://result.test"}]},
        )
        tool = "search"
        arguments = {"query": "semantic MCP", "num_results": 1}
        expected = {"search", "get_contents"}

    with vendor.serve() as base:
        config = ServerConfig.stdio(
            bridge,
            str(Path(sys.executable).resolve()),
            [str(SERVERS[bridge]), "--base", base],
            purpose="offline bridge integration",
            state_dir=tmp_path / "state",
        )
        if bridge == "exa":
            config = replace(config, credential=SECRET)
        client = MCPClient()
        try:
            await client.connect(config)
            assert {item.name for item in await client.list_tools()} == expected
            result = await client.call_tool(tool, arguments)
            assert result.is_error is False
            if tool == "search":
                assert result.structured_content == {
                    "results": [
                        {
                            "author": "",
                            "published_date": "",
                            "score": None,
                            "title": "Result",
                            "url": "https://result.test",
                        }
                    ]
                }
            else:
                assert result.structured_content == {
                    "markdown": "Rendered",
                    "title": "Page",
                    "truncated": False,
                    "url": "https://page.test",
                }
        finally:
            await client.disconnect()

    assert len(vendor.requests) == 1
