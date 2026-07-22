from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.cli.ingest import execute
from harness.config import EgressSettings, IngestSettings, MCPSettings, Settings, WorkspaceSettings
from harness.llm.fake import FakeLLM
from harness.store import db, events, memories
from harness.store import ingest as ingest_store
from harness.store import mcp as mcp_store


def _settings(tmp_path, *, enabled: bool = True) -> Settings:
    return Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        ingest=IngestSettings(enabled=enabled),
        mcp=MCPSettings(enabled=True),
        egress=EgressSettings(enabled=True, allowed_hosts=("feeds.example",)),
    )


def _client(tmp_path, *, enabled: bool = True):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    client = TestClient(
        create_app(settings=_settings(tmp_path, enabled=enabled), database=database, llm=FakeLLM())
    )
    return client, database


def _source(database, *, name: str = "calendar"):
    return ingest_store.create_source(
        database,
        name=name,
        transport="mcp",
        transport_ref="calendar-server",
        purpose="Read the operator's chosen calendar metadata",
        tool_allowlist=("list_events",),
        schedule_id=None,
        sensitivity_default="personal",
        trace_id="trace_source",
    )


def _item(database, source_id: str, content: str = "Dentist at 10"):
    return ingest_store.record_item(
        database,
        source_id=source_id,
        content_hash=hashlib.sha256(content.encode()).hexdigest(),
        external_ref="calendar:event-1",
        seen_at="2026-07-19T12:00:00Z",
    ).item


def test_migration_and_configuration_land_dormant(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)

    assert Settings().ingest == IngestSettings(
        enabled=False,
        max_items_per_run=50,
        max_new_memories_per_run=20,
        default_sensitivity="personal",
    )
    assert ingest_store.list_sources(database) == []
    assert ingest_store.list_items(database) == []
    assert ingest_store.list_reviews(database) == []
    with database.connect() as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"ingest_sources", "ingest_items", "memory_review"} <= tables
        memory_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(memories)").fetchall()
        }
        source_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(ingest_sources)").fetchall()
        }
        assert "ingest_item_id" in memory_columns
        assert "tool_allowlist" in source_columns


def test_source_mutation_and_audit_are_atomic_under_crash_injection(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)

    def crash(_connection):
        raise RuntimeError("crash seam")

    with pytest.raises(RuntimeError, match="crash seam"):
        ingest_store.create_source(
            database,
            name="rolled-back",
            transport="mcp",
            transport_ref="calendar-server",
            purpose="calendar metadata",
            tool_allowlist=("list_events",),
            schedule_id=None,
            sensitivity_default="personal",
            trace_id="trace_test",
            after_change=crash,
        )

    assert ingest_store.list_sources(database) == []
    assert not any(event.type == "ingest_source_created" for event in events.list_events(database))


def test_source_tool_allowlist_update_is_validated_audited_and_atomic(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    source = _source(database)

    updated = ingest_store.set_source_tools(
        database,
        source.source_id,
        ("list_events", "get_event", "list_events"),
        purpose="Read explicitly requested calendar events",
        trace_id="trace_tools",
    )
    assert updated.tool_allowlist == ("list_events", "get_event")
    assert updated.purpose == "Read explicitly requested calendar events"
    event = events.list_events(database)[-1]
    assert event.type == "ingest_source_tools_updated"
    assert event.payload == {
        "new_tools": ["list_events", "get_event"],
        "new_purpose": "Read explicitly requested calendar events",
        "old_tools": ["list_events"],
        "old_purpose": "Read the operator's chosen calendar metadata",
        "source_id": source.source_id,
    }

    def crash(_connection):
        raise RuntimeError("crash seam")

    with pytest.raises(RuntimeError, match="crash seam"):
        ingest_store.set_source_tools(
            database,
            source.source_id,
            ("search",),
            trace_id="trace_crash",
            after_change=crash,
        )
    assert ingest_store.get_source(database, source.source_id).tool_allowlist == (
        "list_events",
        "get_event",
    )
    with pytest.raises(ValueError, match="tool allowlist"):
        ingest_store.set_source_tools(database, source.source_id, (), trace_id="trace_empty")


def test_content_hash_is_deduplicated_per_source(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    source = _source(database)
    digest = hashlib.sha256(b"same item").hexdigest()

    first = ingest_store.record_item(
        database,
        source_id=source.source_id,
        content_hash=digest,
        external_ref="item:1",
        seen_at="2026-07-19T12:00:00Z",
    )
    second = ingest_store.record_item(
        database,
        source_id=source.source_id,
        content_hash=digest,
        external_ref="item:renamed",
        seen_at="2026-07-19T12:01:00Z",
    )

    assert first.status == "recorded"
    assert second.status == "duplicate"
    assert second.item.item_id == first.item.item_id
    assert len(ingest_store.list_items(database)) == 1


def test_external_memory_requires_chain_and_enforces_confidence_ceiling(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    source = _source(database)
    item = _item(database, source.source_id)
    values = {
        "subject_key": "calendar.dentist",
        "value": "Dentist at 10",
        "memory_type": "episodic",
        "source_type": "external_calendar",
        "confidence": "inferred",
        "source_span": "Dentist at 10",
        "source_event_id": None,
        "trace_id": "trace_external",
        "session_id": None,
    }

    with pytest.raises(ValueError, match="provenance"):
        memories.write_candidate(database, **values)
    with pytest.raises(ValueError, match="confidence"):
        memories.write_candidate(
            database, **(values | {"ingest_item_id": item.item_id, "confidence": "confirmed"})
        )
    with pytest.raises(ValueError, match="provenance"):
        memories.write_candidate(database, **(values | {"ingest_item_id": "ingitem_deadbeef"}))
    with pytest.raises(ValueError, match="external provenance"):
        memories.write_candidate(
            database,
            **(
                values
                | {
                    "source_type": "user_statement",
                    "confidence": "explicit",
                    "ingest_item_id": item.item_id,
                }
            ),
        )

    result = memories.write_candidate(database, **values, ingest_item_id=item.item_id)
    assert result.status == "written"
    assert result.memory is not None
    assert result.memory.ingest_item_id == item.item_id


def test_external_memory_never_supersedes_a_human_fact(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    source = _source(database)
    item = _item(database, source.source_id)
    human = memories.write_candidate(
        database,
        subject_key="schedule.dentist",
        value="Dentist is at 11",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="My dentist appointment is at 11",
        source_event_id=None,
        trace_id="trace_human",
        session_id=None,
    )

    external = memories.write_candidate(
        database,
        subject_key="schedule.dentist",
        value="Dentist is at 10",
        memory_type="semantic",
        source_type="external_calendar",
        confidence="inferred",
        source_span="Dentist at 10",
        source_event_id=None,
        ingest_item_id=item.item_id,
        trace_id="trace_external",
        session_id=None,
    )

    assert external.status == "conflict"
    assert external.memory == human.memory
    assert memories.list_current(database) == [human.memory]


def test_operator_api_and_cli_bind_only_ratified_transports(tmp_path):
    client, database = _client(tmp_path)
    server = mcp_store.add_server(
        database,
        name="calendar-server",
        transport="stdio",
        command="/bin/true",
        purpose="read calendar metadata",
        trace_id="trace_mcp",
    )
    mcp_store.upsert_snapshot(
        database,
        server.server_id,
        "list_events",
        "a" * 64,
        trace_id="trace_mcp",
    )
    mcp_store.upsert_snapshot(
        database,
        server.server_id,
        "get_event",
        "b" * 64,
        trace_id="trace_mcp",
    )

    with client:
        missing_tool_scope = client.post(
            "/ingest/source",
            json={
                "name": "unscoped",
                "transport": "mcp",
                "transport_ref": "calendar-server",
                "purpose": "read metadata",
            },
        )
        assert missing_tool_scope.status_code == 422
        undiscovered_tool = client.post(
            "/ingest/source",
            json={
                "name": "wrong-tool",
                "transport": "mcp",
                "transport_ref": "calendar-server",
                "purpose": "read metadata",
                "tools": ["missing_tool"],
            },
        )
        assert undiscovered_tool.status_code == 422
        unknown = client.post(
            "/ingest/source",
            json={
                "name": "unknown",
                "transport": "mcp",
                "transport_ref": "missing-server",
                "purpose": "read metadata",
            },
        )
        assert unknown.status_code == 422

        blocked_host = client.post(
            "/ingest/source",
            json={
                "name": "blocked-feed",
                "transport": "web_fetch",
                "transport_ref": "https://blocked.example/feed",
                "purpose": "read feed",
            },
        )
        assert blocked_host.status_code == 422

        source = execute(
            [
                "source-add",
                "calendar",
                "--transport",
                "mcp",
                "--ref",
                "calendar-server",
                "--purpose",
                "read chosen calendar metadata",
                "--tool",
                "list_events",
            ],
            client=client,
        )
        assert source["disabled_at"] is None
        assert source["tool_allowlist"] == ["list_events"]
        updated = execute(
            [
                "source-tools",
                source["source_id"],
                "--tool",
                "list_events",
                "--tool",
                "get_event",
                "--purpose",
                "read explicitly requested calendar event metadata",
            ],
            client=client,
        )
        assert updated["tool_allowlist"] == ["list_events", "get_event"]
        assert updated["purpose"] == "read explicitly requested calendar event metadata"
        undiscovered_update = client.put(
            f"/ingest/source/{source['source_id']}/tools",
            json={"tools": ["missing_tool"]},
        )
        assert undiscovered_update.status_code == 422
        assert execute(["source-list"], client=client)[0]["name"] == "calendar"

        feed = client.post(
            "/ingest/source",
            json={
                "name": "feed",
                "transport": "web_fetch",
                "transport_ref": "https://feeds.example/arxiv",
                "purpose": "read selected feed entries",
                "sensitivity_default": "public",
            },
        )
        assert feed.status_code == 200
        assert feed.json()["tool_allowlist"] == []
        disabled = execute(["source-disable", source["source_id"]], client=client)
        assert disabled["disabled_at"] is not None

    assert len(ingest_store.list_sources(database, include_disabled=False)) == 1


def test_management_routes_reject_internal_context_and_disabled_master_switch(tmp_path):
    client, database = _client(tmp_path)
    header = {"x-nous-tool-execution": "1"}
    request = {
        "name": "calendar",
        "transport": "mcp",
        "transport_ref": "calendar-server",
        "purpose": "read metadata",
        "tools": ["list_events"],
    }
    with client:
        assert client.get("/ingest/source", headers=header).status_code == 403
        assert client.post("/ingest/source", headers=header, json=request).status_code == 403
        assert client.post("/ingest/source/calendar/disable", headers=header).status_code == 403
        assert (
            client.put(
                "/ingest/source/calendar/tools",
                headers=header,
                json={"tools": ["list_events"]},
            ).status_code
            == 403
        )
    assert ingest_store.list_sources(database) == []

    disabled_client, disabled_database = _client(tmp_path / "disabled", enabled=False)
    with disabled_client:
        assert disabled_client.get("/ingest/source").status_code == 409
        assert disabled_client.post("/ingest/source", json=request).status_code == 409
        assert (
            disabled_client.put(
                "/ingest/source/calendar/tools", json={"tools": ["list_events"]}
            ).status_code
            == 409
        )
    assert ingest_store.list_sources(disabled_database) == []
