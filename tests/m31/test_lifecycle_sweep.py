"""M31 acceptance: the sweep flips exactly past-due rows, transactionally, deleting nothing."""

from __future__ import annotations

from contextlib import closing

import pytest

from harness.ids import new_id
from harness.memory import lifecycle
from harness.store import db, events, jobs, memories

PAST = "2026-07-01T00:00:00Z"
NOW = "2026-07-24T12:00:00Z"
FUTURE = "2026-09-01T00:00:00Z"


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _write(database, subject, *, value=None, lifecycle_valid_until=None, validity_class="durable"):
    value = value or f"value for {subject}"
    result = memories.write_candidate(
        database,
        subject_key=subject,
        value=value,
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span=value,
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
        validity_class=validity_class,
        lifecycle_valid_until=lifecycle_valid_until,
    )
    assert result.memory is not None
    return result.memory


def _statuses(database):
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT subject_key, lifecycle_status FROM memories "
            "WHERE tombstoned = 0 ORDER BY subject_key"
        ).fetchall()
    return {row["subject_key"]: row["lifecycle_status"] for row in rows}


def test_sweep_flips_exactly_past_due_rows(database):
    past_due = _write(
        database, "plan.sublet", lifecycle_valid_until=PAST, validity_class="volatile"
    )
    _write(database, "plan.rotation", lifecycle_valid_until=FUTURE, validity_class="seasonal")
    _write(database, "profile.employer")
    # A supersession-closed row also has a past valid_until; the sweep must
    # not reinterpret the supersession contract's closure as expiry.
    _write(database, "profile.city", value="Falls Church")
    superseding = _write(database, "profile.city", value="Reston")
    assert superseding.supersedes is not None

    flipped = lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW)

    assert flipped == 1
    statuses = _statuses(database)
    assert statuses["plan.sublet"] == "stale"
    assert statuses["plan.rotation"] == "active"
    assert statuses["profile.employer"] == "active"
    assert statuses["profile.city"] == "active"

    expired = [event for event in events.list_events(database) if event.type == "memory_expired"]
    assert len(expired) == 1
    payload = expired[0].payload
    assert payload["memory_id"] == past_due.memory_id
    assert payload["validity_class"] == "volatile"
    # Payloads carry ids and classes, never memory content.
    assert "value for" not in str(payload)

    # Expiry is a status flip only: nothing deleted, content and index intact.
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT value, tombstoned, valid_until FROM memories WHERE memory_id = ?",
            (past_due.memory_id,),
        ).fetchone()
    assert row["value"] == "value for plan.sublet"
    assert row["tombstoned"] == 0
    assert row["valid_until"] is None


def test_sweep_is_idempotent(database):
    _write(database, "plan.sublet", lifecycle_valid_until=PAST, validity_class="volatile")
    assert lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW) == 1
    assert lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW) == 0


def test_sweep_skips_tombstoned_rows(database):
    memory = _write(database, "plan.sublet", lifecycle_valid_until=PAST, validity_class="volatile")
    memories.delete(database, memory.memory_id, trace_id=new_id("trace"))
    assert lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW) == 0


def test_sweep_transitions_commit_per_row(database, monkeypatch):
    first = _write(database, "plan.a", lifecycle_valid_until=PAST, validity_class="volatile")
    second = _write(database, "plan.b", lifecycle_valid_until=PAST, validity_class="volatile")

    original = events.append
    calls = {"count": 0}

    def failing_append(connection, **kwargs):
        if kwargs.get("event_type") == "memory_expired":
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("injected failure")
        return original(connection, **kwargs)

    monkeypatch.setattr(events, "append", failing_append)
    with pytest.raises(RuntimeError):
        lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW)
    monkeypatch.undo()

    # Each transition is one transaction: the first flip committed with its
    # event, the failed one rolled back whole.
    statuses = {
        first.memory_id: memories.get(database, first.memory_id).lifecycle_status,
        second.memory_id: memories.get(database, second.memory_id).lifecycle_status,
    }
    assert sorted(statuses.values()) == ["active", "stale"]
    expired = [event for event in events.list_events(database) if event.type == "memory_expired"]
    assert len(expired) == 1
    assert expired[0].payload["memory_id"] in statuses
    assert statuses[expired[0].payload["memory_id"]] == "stale"


def test_operator_status_change_is_evented_and_reversible(database):
    memory = _write(database, "plan.sublet", lifecycle_valid_until=PAST, validity_class="volatile")
    lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW)

    restored = lifecycle.set_status(database, memory.memory_id, "active", trace_id=new_id("trace"))
    assert restored.lifecycle_status == "active"
    archived = lifecycle.set_status(
        database, memory.memory_id, "archived", trace_id=new_id("trace")
    )
    assert archived.lifecycle_status == "archived"

    types = [event.type for event in events.list_events(database)]
    assert "memory_lifecycle_restored" in types
    assert "memory_marked_stale" in types  # archived is an operator stale-tier flip

    with pytest.raises(ValueError):
        lifecycle.set_status(database, memory.memory_id, "deleted", trace_id=new_id("trace"))
    with pytest.raises(LookupError):
        lifecycle.set_status(database, "mem_missing1", "stale", trace_id=new_id("trace"))


def test_maintenance_enqueues_sweep_only_when_enabled(database):
    jobs.schedule_maintenance(
        database,
        recent_turn_budget=8000,
        consolidation_trigger_sessions=3,
        lifecycle_enabled=False,
    )
    assert [job for job in jobs.list_all(database) if job.kind == "lifecycle_sweep"] == []

    jobs.schedule_maintenance(
        database,
        recent_turn_budget=8000,
        consolidation_trigger_sessions=3,
        lifecycle_enabled=True,
    )
    sweeps = [job for job in jobs.list_all(database) if job.kind == "lifecycle_sweep"]
    assert len(sweeps) == 1

    # A queued or fresh sweep suppresses another enqueue.
    jobs.schedule_maintenance(
        database,
        recent_turn_budget=8000,
        consolidation_trigger_sessions=3,
        lifecycle_enabled=True,
    )
    sweeps = [job for job in jobs.list_all(database) if job.kind == "lifecycle_sweep"]
    assert len(sweeps) == 1
