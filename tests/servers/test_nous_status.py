"""Acceptance tests for the nous-status stdio MCP server (real process spawn)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2] / "servers" / "nous_status.py"


class ServerProcess:
    def __init__(self, *args: str, cwd: Path | None = None) -> None:
        self.process = subprocess.Popen(
            [sys.executable, str(SERVER), *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
        )
        self._next_id = 0

    def request(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        message = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        assert self.process.stdin is not None and self.process.stdout is not None
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())

    def notify(self, method: str) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.process.stdin.flush()

    def send_raw(self, line: str) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()

    def close(self) -> int:
        assert self.process.stdin is not None
        self.process.stdin.close()
        self.process.wait(timeout=5)
        return self.process.returncode


def call_text(server: ServerProcess, tool: str) -> dict:
    response = server.request("tools/call", {"name": tool, "arguments": {}})
    result = response["result"]
    assert result["isError"] is False
    return json.loads(result["content"][0]["text"])


def test_handshake_list_and_every_tool(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    (store / "harness.db").write_bytes(b"x" * 128)
    server = ServerProcess("--disk", f"data={tmp_path}", "--store-dir", str(store), cwd=tmp_path)
    try:
        init = server.request("initialize", {"protocolVersion": "2025-11-25"})
        assert init["result"]["protocolVersion"] == "2025-11-25"
        assert init["result"]["serverInfo"]["name"] == "nous-status"
        server.notify("notifications/initialized")

        tools = server.request("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert names == {"server_info", "disk_usage", "data_store_status", "backup_status"}
        assert all(tool["inputSchema"]["additionalProperties"] is False for tool in tools)

        info = call_text(server, "server_info")
        assert info["guarantees"].startswith("read-only")

        disks = call_text(server, "disk_usage")
        assert disks["data"]["total_bytes"] > 0 and disks["data"]["free_bytes"] > 0

        stores = call_text(server, "data_store_status")
        assert stores["files"][0]["name"] == "harness.db"
        assert stores["files"][0]["size_bytes"] == 128

        backups = call_text(server, "backup_status")
        assert backups["configured"] is False
    finally:
        assert server.close() == 0


def test_protocol_robustness_and_unknown_inputs(tmp_path):
    server = ServerProcess(cwd=tmp_path)
    try:
        server.send_raw("this is not json")
        server.notify("notifications/whatever")
        assert server.request("ping")["result"] == {}
        unknown = server.request("no/such/method")
        assert unknown["error"]["code"] == -32601
        bad_tool = server.request("tools/call", {"name": "rm_rf", "arguments": {}})
        assert bad_tool["result"]["isError"] is True
    finally:
        assert server.close() == 0


def test_missing_paths_degrade_to_data_not_errors(tmp_path):
    server = ServerProcess(
        "--disk",
        "gone=/definitely/not/a/mount",
        "--store-dir",
        str(tmp_path / "absent"),
        "--backup-dir",
        str(tmp_path / "absent2"),
        cwd=tmp_path,
    )
    try:
        server.request("initialize", {"protocolVersion": "2025-11-25"})
        assert "unavailable" in call_text(server, "disk_usage")["gone"]
        assert "unavailable" in call_text(server, "data_store_status")
        assert "unavailable" in call_text(server, "backup_status")
    finally:
        assert server.close() == 0


def test_audit_guarantees_pinned_in_source_and_behavior(tmp_path):
    source = SERVER.read_text(encoding="utf-8")
    for forbidden in ("import socket", "import subprocess", "import httpx", "import mcp"):
        assert forbidden not in source
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith(("import ", "from ")):
            module = stripped.split()[1].split(".")[0]
            assert module in {
                "__future__",
                "argparse",
                "json",
                "os",
                "sys",
                "time",
                "pathlib",
                "typing",
            }, f"non-stdlib or unexpected import: {stripped}"

    before = set(tmp_path.iterdir())
    server = ServerProcess(cwd=tmp_path)
    try:
        server.request("initialize", {"protocolVersion": "2025-11-25"})
        for tool in ("server_info", "disk_usage", "data_store_status", "backup_status"):
            server.request("tools/call", {"name": tool, "arguments": {}})
    finally:
        assert server.close() == 0
    assert set(tmp_path.iterdir()) == before, "server wrote to its working directory"
