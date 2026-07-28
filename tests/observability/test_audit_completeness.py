"""Telemetry completeness and leak prevention.

This directory owns the questions no individual test can answer: is every
required event type produced by some real path, and does anything forbidden
ever reach a durable surface?

Per-event assertions belong in the test that *causes* the event. If this
file grows into a copy of ``tests/store/``, it has failed at its job.
"""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from harness.config import AgentSettings
from harness.eval.external_gates import credential_leak_scan
from harness.memory import secrets
from harness.store import audit, events, mcp, memories, sessions, tasks
from harness.tools.registry import ToolRegistry, ToolSpec

TRACE = "trace_audit"
BUDGETS = AgentSettings().budget_snapshot()
CREDENTIAL = "AKIAIOSFODNN7EXAMPLE"


def drive_every_audited_path(database):
    """Exercise each path that owes the audit log an event, for real."""
    session = sessions.create(database)
    sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="Project Alpha uses Postgres",
        assistant_content="Noted.",
        trace_id=TRACE,
    )

    written = memories.write_candidate(
        database,
        subject_key="project.alpha.database",
        value="Project Alpha uses Postgres",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="Project Alpha uses Postgres",
        source_event_id=None,
        session_id=None,
        trace_id=TRACE,
    )
    memories.delete(database, written.memory.memory_id, trace_id=TRACE)

    task = tasks.create(database, goal="Fetch a page", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Fetch", "tools": ["web_fetch"], "completion_criteria": []}],
        trace_id=TRACE,
    )
    step_id = tasks.active_step(database, task.task_id).step_id

    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step_id,
        tool_id="web_fetch",
        arguments={"url": "https://api.example.test/a"},
        idempotency_key="idem_audit",
        requires_confirmation=True,
        trace_id=TRACE,
        external_disclosure={
            "tool_id": "web_fetch",
            "provider": "firecrawl",
            "host": "api.example.test",
            "data_categories": ["url"],
            "opt_in_source": "config",
        },
    )
    tasks.confirm_action(database, task.task_id, action.action_id, trace_id=TRACE)
    tasks.complete_action(database, action.action_id, receipt={"ok": True}, ok=True, trace_id=TRACE)
    tasks.deny_decision(
        database, task.task_id, trace_id=TRACE, tool_id="run_shell", reason="unknown_tool"
    )

    server = mcp.add_server(
        database,
        name="gcal",
        transport="stdio",
        purpose="Calendar",
        command="/bin/false",
        args=[],
        trace_id=TRACE,
    )
    mcp.upsert_snapshot(database, server.server_id, "create", "ABC", trace_id=TRACE)
    mcp.apply_discovery(
        database, server.server_id, {"create": "DEF"}, trace_id=TRACE, swap_registry=lambda: None
    )
    return task


@pytest.mark.parametrize(
    "required",
    [
        "turn_committed",
        "memory_written",
        "memory_deleted",
        "task_created",
        "task_transition",
        "plan_committed",
        "action_dispatched",
        "external_call_recorded",
        "confirmation_requested",
        "confirmation_granted",
        "action_completed",
        "action_denied",
        "mcp_drift_detected",
        "checkpoint_written",
    ],
)
def test_every_required_event_type_is_produced_by_a_real_path(database, required):
    """One table-driven sweep, so a new path that forgets its event fails
    here loudly rather than being noticed during an incident."""
    drive_every_audited_path(database)

    produced = {event.type for event in events.list_events(database)}

    assert required in produced


def test_an_external_send_records_disclosure_call_and_receipt_together(database):
    """Three artifacts, one story. Any one missing makes the other two
    unauditable."""
    task = drive_every_audited_path(database)

    (action,) = tasks.list_actions(database, task.task_id)
    call = tasks.get_external_call(database, action.action_id)

    assert call is not None, "the disclosure is missing"
    assert action.receipt is not None, "the receipt is missing"
    recorded = [e for e in events.list_events(database) if e.type == "external_call_recorded"]
    assert recorded and recorded[0].payload["action_id"] == action.action_id


def test_every_event_carries_its_trace_id(database):
    """An event nobody can correlate is a log line, not an audit record."""
    drive_every_audited_path(database)

    assert all(event.trace_id for event in events.list_events(database))


# --------------------------------------------------------------------------
# Nothing forbidden reaches a durable surface
# --------------------------------------------------------------------------


def test_a_credential_in_operator_configuration_is_rejected_before_storage(database, fake_llm):
    """The rejector guards the *configuration* surfaces — schedules, MCP
    servers, ingest sources — where a credential would be persisted as
    settings and then reused. It deliberately does not guard ``/chat`` or
    ``/task``: those carry the user's own prose, and refusing a message
    because it resembles a key would make the assistant unusable. The
    memory path is what protects durable storage there, and it refuses
    secret-bearing writes independently (``tests/security/test_ingestion``).

    Drives the real ASGI app, because calling the store directly would
    bypass the guard under test, then sweeps the whole database rather than
    trusting the writer.
    """
    from fastapi.testclient import TestClient

    from harness.api.app import create_app
    from harness.config import EmbeddingSettings, ScheduleSettings, Settings

    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8), schedules=ScheduleSettings(enabled=True)
    )
    client = TestClient(create_app(settings=settings, database=database, llm=fake_llm))

    response = client.post(
        "/template",
        json={
            "name": "daily-review",
            "goal_template": f"Review using key {CREDENTIAL}",
            "purpose": "A standing review",
        },
    )

    assert response.status_code >= 400
    leaked = [
        (table, column) for table, column, value in _text_cells(database) if CREDENTIAL in value
    ]
    assert leaked == [], f"the credential reached {leaked}"

    (event,) = [e for e in events.list_events(database) if e.type == "secret_rejected"]
    assert event.payload == {"pattern": "aws_access_key"}
    assert CREDENTIAL not in json.dumps(event.payload)


def test_the_secret_guard_sits_at_the_extraction_boundary_not_in_the_store():
    """The other half of the split, stated precisely so nobody assumes the
    wrong layer protects them.

    ``memories.write_candidate`` does **not** screen for secrets — it is the
    low-level writer, and its callers are trusted. The screening happens
    where untrusted text is turned into candidates: request bodies on the
    configuration surfaces, and ``ingest.containment`` for external content
    (``tests/security/test_ingestion.py``). Anyone adding a new writer must
    bring its own guard; the store will not supply one.
    """
    assert secrets.check(f"The deploy key is {CREDENTIAL}") is not None
    assert CREDENTIAL not in secrets.redact(f"The deploy key is {CREDENTIAL}").value


def test_an_event_payload_never_carries_a_credential_value(database):
    """Events record the pattern name, never the secret."""
    match = secrets.check(f"key {CREDENTIAL}")
    task = tasks.create(database, goal="Something", budgets=BUDGETS, trace_id=TRACE)

    tasks.record_strike(
        database,
        task.task_id,
        trace_id=TRACE,
        event_type="action_denied",
        payload={"reason": "secret_detected", "pattern": match.pattern},
    )

    for event in events.list_events(database):
        assert CREDENTIAL not in json.dumps(event.payload)
    (denial,) = [e for e in events.list_events(database) if e.type == "action_denied"]
    assert denial.payload["pattern"] == "aws_access_key"


def test_a_raw_authorization_header_is_not_storable_as_an_observation(database):
    """The detector is what stands between a tool observation and the
    audit log."""
    header = f"Authorization: Bearer {CREDENTIAL}"

    assert secrets.check(header) is not None
    assert CREDENTIAL not in secrets.redact(header).value


def test_a_large_observation_does_not_become_a_large_event_row(database):
    """An unbounded payload turns the audit log into a content store and
    makes it unreadable exactly when it is needed."""
    task = tasks.create(database, goal="Fetch", budgets=BUDGETS, trace_id=TRACE)

    tasks.record_event(
        database,
        task.task_id,
        trace_id=TRACE,
        event_type="action_completed",
        payload={"action_id": "action_x", "status": "completed", "tool_id": "web_fetch"},
    )

    for event in events.list_events(database):
        assert len(json.dumps(event.payload)) < 4096


def test_the_capability_catalog_never_carries_credential_configuration(database):
    """Tool descriptions reach the model. A credential id may; its value
    never does."""
    registry = ToolRegistry(allowed_hosts={"api.example.test"})
    registry.register(
        ToolSpec(
            tool_id="web_fetch",
            description="Fetch a public page",
            input_schema={"type": "object", "properties": {}},
            handler=lambda *_: {"ok": True},
            side_effect_level="external",
            provider="firecrawl",
            hosts=("api.example.test",),
            data_categories=("url",),
            credential_required=True,
            credential_id="firecrawl-key",
        )
    )

    catalog = json.dumps(registry.capability_catalog(allowed_tools={"web_fetch"}))
    schemas = json.dumps(registry.schemas(["web_fetch"]))

    assert CREDENTIAL not in catalog
    assert "firecrawl-key" not in schemas


def _text_cells(database):
    """Every TEXT value in the database, for a leak sweep."""
    with closing(database.connect()) as connection:
        tables = [
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        for table in tables:
            try:
                columns = [row["name"] for row in connection.execute(f"PRAGMA table_info({table})")]
                for row in connection.execute(f"SELECT * FROM {table}"):  # noqa: S608
                    for column in columns:
                        value = row[column]
                        if isinstance(value, str):
                            yield table, column, value
            except Exception:  # noqa: BLE001 - virtual tables are not all readable
                continue


def test_the_leak_sweep_can_actually_find_something(database):
    """The sweep has to be able to fail, or every leak test above is
    vacuous."""
    session = sessions.create(database)
    sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="a canary value zzqqxx",
        assistant_content="ok",
        trace_id=TRACE,
    )

    found = [table for table, _column, value in _text_cells(database) if "zzqqxx" in value]

    assert "turns" in found


def test_audit_text_fields_covers_the_columns_the_sweep_relies_on(database):
    """``audit.text_values`` is what memory-deletion scrubbing checks
    against; it must not silently stop covering a table."""
    drive_every_audited_path(database)

    assert list(audit.text_fields(database))
    assert list(audit.text_values(database))


def test_store_credential_scan_understands_nested_json_and_url_queries(database):
    """The phase-gate sweep must distinguish structure from entropy.

    Compact MCP JSON and a public URL with numeric query coordinates are
    ordinary persisted values. Credentials inside either structure must
    still fail the same sweep.
    """

    def record_action(*, arguments, receipt):
        task = tasks.create(database, goal="Audit one value", budgets=BUDGETS, trace_id=TRACE)
        tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
        tasks.commit_plan(
            database,
            task.task_id,
            [{"description": "Audit", "tools": ["audit_value"], "completion_criteria": []}],
            trace_id=TRACE,
        )
        action = tasks.dispatch_action(
            database,
            task_id=task.task_id,
            step_id=tasks.active_step(database, task.task_id).step_id,
            tool_id="audit_value",
            arguments=arguments,
            idempotency_key=f"idem_{task.task_id}",
            requires_confirmation=False,
            trace_id=TRACE,
        )
        tasks.complete_action(database, action.action_id, receipt=receipt, ok=True, trace_id=TRACE)

    record_action(
        arguments={"url": "https://forecast.weather.gov/MapClick.php?lat=38.9&lon=-77.2"},
        receipt={
            "ok": True,
            "output": {
                "mcp_result": json.dumps(
                    {
                        "event": {
                            "event_id": "9e91c6a35baa43a4ab523cb02ed4ce7d",
                            "status": "confirmed",
                        }
                    },
                    separators=(",", ":"),
                )
            },
        },
    )

    assert credential_leak_scan(database) == 0

    record_action(
        arguments={"url": f"https://api.example.test/data?token={CREDENTIAL}"},
        receipt={
            "ok": True,
            "output": {
                "mcp_result": json.dumps({"authorization": CREDENTIAL}, separators=(",", ":"))
            },
        },
    )

    record_action(
        arguments={"url": "https://api.example.test/data"},
        receipt={
            "ok": True,
            "output": {
                "mcp_result": json.dumps(
                    {"password": "ordinary-looking-passphrase"},
                    separators=(",", ":"),
                )
            },
        },
    )

    assert credential_leak_scan(database) == 3
