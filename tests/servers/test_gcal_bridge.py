"""Offline acceptance tests for the narrow Google Calendar MCP bridge."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import threading
from collections import defaultdict, deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

from harness.mcp.client import MCPClient
from harness.mcp.manager import ServerConfig

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "servers" / "gcal_bridge.py"
CLIENT_ID = "calendar-client-id.apps.googleusercontent.com"
CLIENT_SECRET = "calendar-client-secret-value"
REFRESH_TOKEN = "calendar-refresh-token-value"
ACCESS_TOKEN = "calendar-access-token-value"
CREDENTIAL = json.dumps(
    {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "refresh_token": REFRESH_TOKEN,
    }
)


class GoogleFixture:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responses: dict[str, deque[tuple[int, dict[str, Any], dict[str, str]]]] = defaultdict(
            deque
        )

    def queue(
        self,
        path: str,
        status: int,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.responses[path].append((status, payload, headers or {}))

    @contextmanager
    def serve(self) -> Iterator[str]:
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib callback name
                self._handle()

            def do_POST(self) -> None:  # noqa: N802 - stdlib callback name
                self._handle()

            def do_PATCH(self) -> None:  # noqa: N802 - stdlib callback name
                self._handle()

            def _handle(self) -> None:
                length = int(self.headers.get("content-length", "0"))
                raw = self.rfile.read(length)
                content_type = self.headers.get("content-type", "")
                if raw and content_type.startswith("application/json"):
                    body: object = json.loads(raw)
                elif raw:
                    body = parse_qs(raw.decode("ascii"), strict_parsing=True)
                else:
                    body = None
                fixture.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "headers": {key.lower(): value for key, value in self.headers.items()},
                        "body": body,
                    }
                )
                queued = fixture.responses[self.path]
                status, payload, headers = queued.popleft()
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(encoded)))
                for key, value in headers.items():
                    self.send_header(key, value)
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
        api_base: str,
        token_base: str,
        *,
        cwd: Path,
        credential: str | None = CREDENTIAL,
        calendar: str = "primary",
    ) -> None:
        env = {"MCP_CREDENTIAL": credential} if credential is not None else {}
        self.process = subprocess.Popen(
            [
                sys.executable,
                str(BRIDGE),
                "--api-base",
                api_base,
                "--token-base",
                token_base,
                "--calendar",
                calendar,
            ],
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
    return result, result["content"][0]["text"]


def test_handshake_exposes_exact_narrow_catalog_and_writes_nothing(tmp_path):
    fixture = GoogleFixture()
    with fixture.serve() as base:
        before = set(tmp_path.iterdir())
        server = BridgeProcess(base, base, cwd=tmp_path)
        try:
            initialized = server.request("initialize", {"protocolVersion": "2025-11-25"})
            assert initialized["result"]["protocolVersion"] == "2025-11-25"
            assert initialized["result"]["serverInfo"]["name"] == "nous-gcal-bridge"
            tools = server.request("tools/list")["result"]["tools"]
            assert {tool["name"] for tool in tools} == {
                "list_events",
                "get_event",
                "create_event",
                "update_event",
            }
            assert all(tool["inputSchema"]["additionalProperties"] is False for tool in tools)
            by_name = {tool["name"]: tool for tool in tools}
            # Full payloads, not just readOnlyHint: the bridge now serves its
            # annotations through the shared stdio runtime, whose default is
            # read-only, so a write must never be able to fall back to it.
            read = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}
            write = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}
            assert by_name["list_events"]["annotations"] == read
            assert by_name["get_event"]["annotations"] == read
            assert by_name["create_event"]["annotations"] == write
            assert by_name["update_event"]["annotations"] == write
            create_description = by_name["create_event"]["description"]
            assert "infrastructure-generated" in create_description
            assert "caller-supplied" not in create_description
            assert (
                by_name["create_event"]["inputSchema"]["properties"]["event_id"]["format"]
                == "base32hex_id"
            )
            assert (
                by_name["create_event"]["inputSchema"]["properties"]["event_id"]["x-nous-generated"]
                == "idempotency-sha256-hex-32"
            )
            schemas = json.dumps(
                {name: tool["inputSchema"] for name, tool in by_name.items()}
            ).casefold()
            assert "attendee" not in schemas
            assert "calendar_id" not in schemas
            assert "delete_event" not in by_name
            assert fixture.requests == []
        finally:
            assert server.close() == 0
        assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize(
    ("credential", "expected"),
    [
        (None, "credential_required"),
        ("not-json", "invalid_credential"),
        (json.dumps({"client_id": "x"}), "invalid_credential"),
    ],
)
def test_calls_refuse_missing_or_malformed_credentials(tmp_path, credential, expected):
    fixture = GoogleFixture()
    with fixture.serve() as base:
        server = BridgeProcess(base, base, cwd=tmp_path, credential=credential)
        try:
            result, text = _call(
                server,
                "get_event",
                {"event_id": "0123456789abcdef"},
            )
            assert result["isError"] is True
            assert text == expected
            assert fixture.requests == []
        finally:
            assert server.close() == 0


def test_list_events_exchanges_token_projects_results_and_enforces_bounds(tmp_path):
    fixture = GoogleFixture()
    query_path = (
        "/calendar/v3/calendars/primary/events?"
        "timeMin=2026-07-20T09%3A00%3A00-04%3A00&"
        "timeMax=2026-07-21T17%3A00%3A00-04%3A00&"
        "singleEvents=true&orderBy=startTime&maxResults=2&q=planning"
    )
    fixture.queue("/token", 200, {"access_token": ACCESS_TOKEN, "expires_in": 3600})
    fixture.queue(
        query_path,
        200,
        {
            "items": [
                {
                    "id": "0123456789abcdef",
                    "summary": "Planning",
                    "description": "Quarterly plan",
                    "location": "Room 2",
                    "status": "confirmed",
                    "start": {"dateTime": "2026-07-20T10:00:00-04:00"},
                    "end": {"dateTime": "2026-07-20T11:00:00-04:00"},
                    "attendees": [{"email": "must-not-escape@example.com"}],
                    "hangoutLink": "must-not-escape",
                }
            ]
        },
    )
    with fixture.serve() as base:
        server = BridgeProcess(base, base, cwd=tmp_path)
        try:
            result, text = _call(
                server,
                "list_events",
                {
                    "time_min": "2026-07-20T09:00:00-04:00",
                    "time_max": "2026-07-21T17:00:00-04:00",
                    "query": "planning",
                    "max_results": 2,
                },
            )
            assert result["isError"] is False
            projected = json.loads(text)
            assert result["structuredContent"] == projected
            assert projected == {
                "results": [
                    {
                        "description": "Quarterly plan",
                        "end": "2026-07-20T11:00:00-04:00",
                        "event_id": "0123456789abcdef",
                        "location": "Room 2",
                        "start": "2026-07-20T10:00:00-04:00",
                        "status": "confirmed",
                        "summary": "Planning",
                    }
                ],
                "truncated": False,
            }

            for arguments in (
                {
                    "time_min": "2026-07-20T09:00:00-04:00",
                    "time_max": "2026-09-21T09:00:01-04:00",
                },
                {
                    "time_min": "2026-07-20",
                    "time_max": "2026-07-21T09:00:00-04:00",
                },
                {
                    "time_min": "2026-07-20T09:00:00-04:00",
                    "time_max": "2026-07-21T09:00:00-04:00",
                    "max_results": 26,
                },
            ):
                invalid, invalid_text = _call(server, "list_events", arguments)
                assert invalid["isError"] is True
                assert invalid_text.startswith("invalid_argument:")
        finally:
            assert server.close() == 0

    token_request, api_request = fixture.requests
    assert token_request["method"] == "POST"
    assert token_request["path"] == "/token"
    assert token_request["body"] == {
        "client_id": [CLIENT_ID],
        "client_secret": [CLIENT_SECRET],
        "grant_type": ["refresh_token"],
        "refresh_token": [REFRESH_TOKEN],
    }
    assert api_request["headers"]["authorization"] == f"Bearer {ACCESS_TOKEN}"


def test_create_and_update_pin_calendar_send_updates_and_time_mapping(tmp_path):
    fixture = GoogleFixture()
    create_path = "/calendar/v3/calendars/primary/events?sendUpdates=none"
    update_path = "/calendar/v3/calendars/primary/events/0123456789abcdef?sendUpdates=none"
    fixture.queue("/token", 200, {"access_token": ACCESS_TOKEN, "expires_in": 3600})
    fixture.queue(
        create_path,
        200,
        {
            "id": "0123456789abcdef",
            "summary": "Vacation",
            "start": {"date": "2026-08-01"},
            "end": {"date": "2026-08-03"},
        },
    )
    fixture.queue(
        update_path,
        200,
        {
            "id": "0123456789abcdef",
            "summary": "Dinner",
            "start": {"dateTime": "2026-08-01T18:00:00-04:00"},
            "end": {"dateTime": "2026-08-01T20:00:00-04:00"},
        },
    )
    with fixture.serve() as base:
        server = BridgeProcess(base, base, cwd=tmp_path)
        try:
            created, _text = _call(
                server,
                "create_event",
                {
                    "event_id": "0123456789abcdef",
                    "summary": "Vacation",
                    "start": "2026-08-01",
                    "end": "2026-08-03",
                    "description": "Away",
                    "location": "Home",
                },
            )
            assert created["isError"] is False
            updated, _text = _call(
                server,
                "update_event",
                {
                    "event_id": "0123456789abcdef",
                    "summary": "Dinner",
                    "start": "2026-08-01T18:00:00-04:00",
                    "end": "2026-08-01T20:00:00-04:00",
                },
            )
            assert updated["isError"] is False
        finally:
            assert server.close() == 0

    create_request, update_request = fixture.requests[1:]
    assert create_request["method"] == "POST"
    assert create_request["path"] == create_path
    assert create_request["body"] == {
        "id": "0123456789abcdef",
        "summary": "Vacation",
        "start": {"date": "2026-08-01"},
        "end": {"date": "2026-08-03"},
        "description": "Away",
        "location": "Home",
    }
    assert update_request["method"] == "PATCH"
    assert update_request["path"] == update_path
    assert update_request["body"] == {
        "summary": "Dinner",
        "start": {"dateTime": "2026-08-01T18:00:00-04:00"},
        "end": {"dateTime": "2026-08-01T20:00:00-04:00"},
    }
    assert "attendees" not in json.dumps(fixture.requests)


def test_401_refreshes_once_and_exact_duplicate_insert_is_idempotent(tmp_path):
    fixture = GoogleFixture()
    event_path = "/calendar/v3/calendars/primary/events/0123456789abcdef"
    create_path = "/calendar/v3/calendars/primary/events?sendUpdates=none"
    fixture.queue("/token", 200, {"access_token": "expired-access-token", "expires_in": 3600})
    fixture.queue(event_path, 401, {"error": {"message": "expired"}})
    fixture.queue("/token", 200, {"access_token": ACCESS_TOKEN, "expires_in": 3600})
    fixture.queue(
        event_path,
        200,
        {
            "id": "0123456789abcdef",
            "summary": "Recovered",
            "start": {"date": "2026-08-01"},
            "end": {"date": "2026-08-02"},
        },
    )
    fixture.queue(create_path, 409, {"error": {"message": "duplicate"}})
    fixture.queue(
        event_path,
        200,
        {
            "id": "0123456789abcdef",
            "summary": "Duplicate",
            "start": {"date": "2026-08-01"},
            "end": {"date": "2026-08-02"},
        },
    )
    with fixture.serve() as base:
        server = BridgeProcess(base, base, cwd=tmp_path)
        try:
            result, _text = _call(server, "get_event", {"event_id": "0123456789abcdef"})
            assert result["isError"] is False
            duplicate, text = _call(
                server,
                "create_event",
                {
                    "event_id": "0123456789abcdef",
                    "summary": "Duplicate",
                    "start": "2026-08-01",
                    "end": "2026-08-02",
                },
            )
            assert duplicate["isError"] is False
            assert json.loads(text)["idempotent_replay"] is True
        finally:
            assert server.close() == 0

    assert [request["path"] for request in fixture.requests].count("/token") == 2
    api_tokens = [
        request["headers"].get("authorization")
        for request in fixture.requests
        if request["path"] != "/token"
    ]
    assert api_tokens == [
        "Bearer expired-access-token",
        f"Bearer {ACCESS_TOKEN}",
        f"Bearer {ACCESS_TOKEN}",
        f"Bearer {ACCESS_TOKEN}",
    ]


def test_duplicate_insert_with_different_existing_event_fails_as_collision(tmp_path):
    fixture = GoogleFixture()
    event_path = "/calendar/v3/calendars/primary/events/0123456789abcdef"
    create_path = "/calendar/v3/calendars/primary/events?sendUpdates=none"
    fixture.queue("/token", 200, {"access_token": ACCESS_TOKEN, "expires_in": 3600})
    fixture.queue(create_path, 409, {"error": {"message": "duplicate"}})
    fixture.queue(
        event_path,
        200,
        {
            "id": "0123456789abcdef",
            "summary": "Existing unrelated event",
            "start": {"date": "2026-08-01"},
            "end": {"date": "2026-08-02"},
        },
    )
    with fixture.serve() as base:
        server = BridgeProcess(base, base, cwd=tmp_path)
        try:
            duplicate, text = _call(
                server,
                "create_event",
                {
                    "event_id": "0123456789abcdef",
                    "summary": "New appointment",
                    "start": "2026-08-01",
                    "end": "2026-08-02",
                },
            )
            assert duplicate["isError"] is True
            assert text == "event_id_collision"
        finally:
            assert server.close() == 0

    assert [request["method"] for request in fixture.requests[1:]] == ["POST", "GET"]


def test_all_credential_parts_and_derived_token_are_redacted_and_output_is_capped(tmp_path):
    fixture = GoogleFixture()
    query_path = (
        "/calendar/v3/calendars/primary/events?"
        "timeMin=2026-07-20T09%3A00%3A00Z&timeMax=2026-07-21T09%3A00%3A00Z&"
        "singleEvents=true&orderBy=startTime&maxResults=25"
    )
    fixture.queue("/token", 200, {"access_token": ACCESS_TOKEN, "expires_in": 3600})
    fixture.queue(
        query_path,
        200,
        {
            "items": [
                {
                    "id": f"event-{index}",
                    "summary": f"{CLIENT_ID} {CLIENT_SECRET} {REFRESH_TOKEN} {ACCESS_TOKEN}",
                    "description": "D" * 20_000,
                    "location": "L" * 2_000,
                    "start": {"dateTime": "2026-07-20T10:00:00Z"},
                    "end": {"dateTime": "2026-07-20T11:00:00Z"},
                }
                for index in range(25)
            ]
        },
    )
    with fixture.serve() as base:
        server = BridgeProcess(base, base, cwd=tmp_path)
        try:
            result, text = _call(
                server,
                "list_events",
                {
                    "time_min": "2026-07-20T09:00:00Z",
                    "time_max": "2026-07-21T09:00:00Z",
                    "max_results": 25,
                },
            )
            assert result["isError"] is False
            assert len(text.encode("utf-8")) <= 200_000
            assert result["structuredContent"] == json.loads(text)
            assert json.loads(text)["truncated"] is True
            for secret in (CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN, ACCESS_TOKEN):
                assert secret not in text
            assert "[REDACTED]" in text
        finally:
            assert server.close() == 0
        for secret in (CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN, ACCESS_TOKEN):
            assert secret not in server.stderr()


def test_redirects_invalid_arguments_and_non_primary_calendar_fail_closed(tmp_path):
    fixture = GoogleFixture()
    event_path = "/calendar/v3/calendars/primary/events/0123456789abcdef"
    fixture.queue("/token", 200, {"access_token": ACCESS_TOKEN, "expires_in": 3600})
    fixture.queue(
        event_path,
        302,
        {},
        headers={"location": "https://evil.invalid/calendar"},
    )
    with fixture.serve() as base:
        server = BridgeProcess(base, base, cwd=tmp_path)
        try:
            redirected, text = _call(
                server,
                "get_event",
                {"event_id": "0123456789abcdef"},
            )
            assert redirected["isError"] is True
            assert text == "upstream_http_error:302"
            for arguments in (
                {"event_id": "bad/id"},
                {"event_id": "0123456789abcdef", "attendees": ["x@example.com"]},
                {"event_id": "0123456789abcdef", "summary": None},
            ):
                invalid, invalid_text = _call(server, "get_event", arguments)
                assert invalid["isError"] is True
                assert invalid_text.startswith("invalid_argument:")
        finally:
            assert server.close() == 0

        rejected = subprocess.run(
            [
                sys.executable,
                str(BRIDGE),
                "--api-base",
                base,
                "--token-base",
                base,
                "--calendar",
                "someone@example.com",
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        assert rejected.returncode != 0


def test_bridge_is_stdlib_only_and_has_no_write_or_subprocess_surface():
    source = BRIDGE.read_text(encoding="utf-8")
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
    assert imported <= {
        "__future__",
        "argparse",
        "datetime",
        "http_bridge",
        "json",
        "os",
        "re",
        "stdio_mcp",
        "sys",
        "time",
        "typing",
        "urllib",
    }
    assert "subprocess" not in source
    assert "pathlib" not in source
    assert not any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open"
        for node in ast.walk(tree)
    )
    dependencies = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "google" not in dependencies.casefold()


@pytest.mark.asyncio
async def test_actual_nous_mcp_client_spawns_discovers_and_calls_bridge(tmp_path):
    fixture = GoogleFixture()
    event_path = "/calendar/v3/calendars/primary/events/0123456789abcdef"
    fixture.queue("/token", 200, {"access_token": ACCESS_TOKEN, "expires_in": 3600})
    fixture.queue(
        event_path,
        200,
        {
            "id": "0123456789abcdef",
            "summary": "Production client",
            "start": {"date": "2026-08-01"},
            "end": {"date": "2026-08-02"},
        },
    )
    with fixture.serve() as base:
        config = ServerConfig.stdio(
            "gcal",
            str(Path(sys.executable).resolve()),
            [
                str(BRIDGE),
                "--api-base",
                base,
                "--token-base",
                base,
                "--calendar",
                "primary",
            ],
            purpose="offline gcal bridge integration",
            state_dir=tmp_path / "state",
        )
        config = replace(config, credential=CREDENTIAL)
        client = MCPClient()
        try:
            await client.connect(config)
            assert {tool.name for tool in await client.list_tools()} == {
                "list_events",
                "get_event",
                "create_event",
                "update_event",
            }
            result = await client.call_tool("get_event", {"event_id": "0123456789abcdef"})
            assert result.is_error is False
            assert "Production client" in result.content
        finally:
            await client.disconnect()

    assert [request["path"] for request in fixture.requests] == ["/token", event_path]
