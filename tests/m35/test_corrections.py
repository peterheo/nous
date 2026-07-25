"""M35 acceptance: correction kinds round-trip to rows attributed to actions."""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from harness.store import db, grants
from harness.store.events import list_events

TRACE = "trace_00000001"


def test_every_kind_round_trips_attributed_to_its_action(database, seed_action):
    action_id = seed_action(
        tool_id="mcp.gcal.create_event",
        arguments={"calendar_id": "primary"},
        created_at="2026-07-20T00:00:00Z",
    )
    for kind in grants.CORRECTION_KINDS:
        correction = grants.record_correction(
            database, action_id=action_id, kind=kind, trace_id=TRACE
        )
        assert correction.action_id == action_id
        assert correction.kind == kind

    stored = grants.list_corrections(database, action_id=action_id)
    assert {correction.kind for correction in stored} == set(grants.CORRECTION_KINDS)
    assert all(correction.correction_id.startswith("corr_") for correction in stored)


def test_correction_and_event_commit_together(database, seed_action):
    action_id = seed_action(
        tool_id="mcp.exa.search",
        arguments={"query": "weather"},
        created_at="2026-07-20T00:00:00Z",
    )
    grants.record_correction(database, action_id=action_id, kind="undo", trace_id=TRACE)

    events = [event for event in list_events(database) if event.type == "correction_recorded"]
    assert len(events) == 1
    payload = events[0].payload
    assert payload["action_id"] == action_id
    assert payload["kind"] == "undo"
    assert payload["tool_id"] == "mcp.exa.search"
    # Payloads carry ids, hashes, and counts — never argument values.
    assert "weather" not in str(payload)
    assert "arguments" not in payload


def test_unknown_kind_is_refused(database, seed_action):
    action_id = seed_action(
        tool_id="mcp.exa.search",
        arguments={"query": "weather"},
        created_at="2026-07-20T00:00:00Z",
    )
    with pytest.raises(ValueError, match="correction kind"):
        grants.record_correction(database, action_id=action_id, kind="approve", trace_id=TRACE)
    assert grants.list_corrections(database, action_id=action_id) == []


def test_correction_requires_an_existing_action(database):
    with pytest.raises(LookupError):
        grants.record_correction(database, action_id="action_deadbeef", kind="flag", trace_id=TRACE)
    assert list_events(database) == []


def test_corrections_reference_actions_by_foreign_key(database):
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction(database) as connection:
            connection.execute(
                "INSERT INTO corrections (correction_id, action_id, kind, created_at) "
                "VALUES ('corr_00000001', 'action_missing', 'undo', '2026-07-20T00:00:00Z')"
            )


def test_corrections_are_append_only_evidence(database, seed_action):
    """Nothing in the harness edits or deletes a correction row."""
    action_id = seed_action(
        tool_id="mcp.gcal.create_event",
        arguments={"calendar_id": "primary"},
        created_at="2026-07-20T00:00:00Z",
    )
    grants.record_correction(database, action_id=action_id, kind="edit", trace_id=TRACE)
    assert not hasattr(grants, "delete_correction")
    assert not hasattr(grants, "update_correction")
    with closing(database.connect()) as connection:
        count = connection.execute("SELECT COUNT(*) FROM corrections").fetchone()[0]
    assert count == 1
