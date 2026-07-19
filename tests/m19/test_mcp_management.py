from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.cli.mcp import execute
from harness.config import MCPSettings, Settings, WorkspaceSettings
from harness.llm.fake import FakeLLM
from harness.mcp.manager import ServerConfig
from harness.store import db, events, tasks
from harness.store import mcp as mcp_store


class FakeManager:
    def __init__(self) -> None:
        self.connected: list[str] = []
        self.disconnected: list[str] = []

    async def connect(self, config: ServerConfig):
        self.connected.append(config.name)
        return []

    async def disconnect(self, name: str):
        self.disconnected.append(name)

    async def shutdown(self):
        return None


def _settings(tmp_path, *, enabled=True):
    return Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        mcp=MCPSettings(enabled=enabled),
    )


def _client(tmp_path, *, enabled=True):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    manager = FakeManager()
    app = create_app(
        settings=_settings(tmp_path, enabled=enabled),
        database=database,
        llm=FakeLLM(),
        mcp_manager=manager,
    )
    return TestClient(app), database, manager


def test_migration_ships_with_zero_servers(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    with database.connect() as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'mcp_%'"
            )
        }
    assert tables == {"mcp_servers", "mcp_tool_policies", "mcp_tool_snapshots"}
    assert mcp_store.list_servers(database) == []


def test_server_mutation_and_event_are_one_transaction(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)

    def fail(_connection):
        raise RuntimeError("crash seam")

    with pytest.raises(RuntimeError, match="crash seam"):
        mcp_store.add_server(
            database,
            name="rolled-back",
            transport="http",
            url="https://mcp.example/mcp",
            purpose="test",
            trace_id="trace_test",
            after_change=fail,
        )
    assert mcp_store.list_servers(database) == []
    assert not any(event.type == "mcp_server_added" for event in events.list_events(database))

    server = mcp_store.add_server(
        database,
        name="demo",
        transport="http",
        url="https://mcp.example/mcp",
        purpose="operator ratified",
        trace_id="trace_test",
    )
    assert server.name == "demo"
    assert events.list_events(database)[-1].type == "mcp_server_added"


def test_removal_atomically_fails_inflight_action_and_routes_task(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    server = mcp_store.add_server(
        database,
        name="demo",
        transport="http",
        url="https://mcp.example/mcp",
        purpose="operator ratified",
        trace_id="trace_test",
    )
    task = tasks.create(
        database,
        goal="Call MCP",
        budgets=_settings(tmp_path).agent.budget_snapshot(),
        trace_id="trace_test",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_test")
    tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "Call echo",
                "tools": ["mcp.demo.echo"],
                "completion_criteria": [],
            }
        ],
        trace_id="trace_test",
    )
    step = tasks.active_step(database, task.task_id)
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="mcp.demo.echo",
        arguments={"text": "hello"},
        idempotency_key="mcp-removal-test",
        trace_id="trace_test",
    )

    removed = mcp_store.remove_server(database, server.server_id, trace_id="trace_test")
    assert removed.name == "demo"
    assert tasks.get_action(database, action.action_id).status == "failed"
    assert tasks.get(database, task.task_id).status == "waiting_for_user"
    assert events.list_events(database)[-1].type == "mcp_server_removed"


def test_cli_api_store_crud_policy_ack_and_removal(tmp_path):
    client, database, manager = _client(tmp_path)
    with client:
        added = execute(
            [
                "add",
                "demo",
                "--url",
                "https://mcp.example/mcp",
                "--purpose",
                "operator ratified",
            ],
            client=client,
        )
        assert added["name"] == "demo"
        assert execute(["list"], client=client)[0]["purpose"] == "operator ratified"

        enabled = execute(["enable", "demo"], client=client)
        assert enabled["enabled"] is True
        assert manager.connected == ["demo"]

        policy = execute(
            [
                "policy",
                "demo",
                "echo",
                "--confirmation",
                "not_required",
                "--receipt",
                "transactional",
            ],
            client=client,
        )
        assert policy["confirmation_policy"] == "not_required"

        mcp_store.upsert_snapshot(
            database,
            server.server_id if (server := mcp_store.get_server(database, "demo")) else "",
            "echo",
            "a" * 64,
            trace_id="trace_test",
        )
        assert execute(["ack", "demo", "echo"], client=client)["acked_snapshot_sha256"] == "a" * 64

        execute(["disable", "demo"], client=client)
        execute(["remove", "demo"], client=client)
        assert manager.disconnected == ["demo", "demo"]
        assert mcp_store.list_servers(database) == []


def test_management_rejects_secrets_and_tool_execution_context_without_persistence(tmp_path):
    client, database, _manager = _client(tmp_path)
    request = {
        "name": "demo",
        "transport": "stdio",
        "command": "/usr/bin/server",
        "args": [],
        "env": {"TOKEN": "Bearer phase5-secret-value"},
        "purpose": "test",
    }
    with client:
        assert client.post("/mcp/servers", json=request).status_code == 400
        assert (
            client.post(
                "/mcp/servers",
                json={
                    "name": "demo",
                    "transport": "http",
                    "url": "https://mcp.example/mcp",
                    "purpose": "test",
                },
                headers={"x-nous-tool-execution": "1"},
            ).status_code
            == 403
        )
    assert mcp_store.list_servers(database) == []
    assert "phase5-secret-value" not in database.path.read_bytes().decode("utf-8", errors="ignore")


def test_disabled_master_switch_returns_409_and_connects_nothing(tmp_path):
    client, database, manager = _client(tmp_path, enabled=False)
    with client:
        assert client.get("/mcp/servers").status_code == 409
        assert (
            client.post(
                "/mcp/servers",
                json={
                    "name": "demo",
                    "transport": "http",
                    "url": "https://mcp.example/mcp",
                    "purpose": "test",
                },
            ).status_code
            == 409
        )
    assert manager.connected == []
    assert mcp_store.list_servers(database) == []


def test_long_arg_registration_is_not_a_secret_false_positive(tmp_path):
    """Compact-JSON serialization must not fuse a clean body into one
    high-entropy token: the first real server registration (nous-status,
    2026-07-19) was rejected exactly this way."""
    client, database, _manager = _client(tmp_path)
    request = {
        "name": "nous-status",
        "transport": "stdio",
        "command": "/usr/local/bin/python3.12",
        "args": [
            "/app/servers/nous_status.py",
            "--disk",
            "root=/",
            "--disk",
            "data=/data",
            "--store-dir",
            "/data",
            "--backup-dir",
            "/data/backups",
        ],
        "purpose": "Read-only host operational health for self-maintenance digests",
    }
    with client:
        assert client.post("/mcp/servers", json=request).status_code == 200
        entropic = dict(request, name="entropic")
        entropic["args"] = [*request["args"], "sk_live_9f8G7h2Kq1Zx4Vb6Nm3Pl5Rt8Wy0Jd2c"]
        assert client.post("/mcp/servers", json=entropic).status_code == 400
    assert {server.name for server in mcp_store.list_servers(database)} == {"nous-status"}
