"""Amendment 2026-07-11: deletion scrubs the served core digest in-transaction."""

from __future__ import annotations

import sqlite3

import pytest

from harness.ids import new_id
from harness.store import core, db, events, jobs, memories, sessions


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _write_memory(database, subject, value):
    return memories.write_candidate(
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
    ).memory


def test_deletion_scrubs_served_digest_lines_immediately(database):
    memory = _write_memory(database, "project.codename", "Aurora")
    core.user_edit(
        database,
        "- Favorite tea: jasmine tea\n- Project codename: Aurora\n- Location: Lisbon",
        trace_id=new_id("trace"),
    )

    memories.delete(database, memory.memory_id, trace_id=new_id("trace"))

    served = core.served(database)
    assert "Aurora" not in served.content
    assert served.content == "- Favorite tea: jasmine tea\n- Location: Lisbon"
    assert served.created_by == "consolidation"
    assert served.pending_review is False
    scrub_events = [
        event for event in events.list_events(database) if event.type == "core_memory_scrubbed"
    ]
    assert len(scrub_events) == 1
    assert scrub_events[0].payload == {"removed_lines": 1, "version": served.version}
    # The scrubbed line's content never enters the event log.
    assert "Aurora" not in scrub_events[0].payload.get("content", "")


def test_deletion_scrub_rolls_back_with_the_rest_of_the_transaction(database):
    memory = _write_memory(database, "project.codename", "Aurora")
    original = core.user_edit(database, "- Project codename: Aurora", trace_id=new_id("trace"))

    def crash(_connection: sqlite3.Connection) -> None:
        raise RuntimeError("injected deletion crash")

    with pytest.raises(RuntimeError, match="injected deletion crash"):
        memories.delete(
            database, memory.memory_id, trace_id=new_id("trace"), after_record_update=crash
        )

    assert core.served(database) == original
    assert memories.get(database, memory.memory_id).value == "Aurora"


def test_deletion_without_served_digest_or_matching_line_is_a_no_op(database):
    matching = _write_memory(database, "profile.city", "Lives in Lisbon")
    memories.delete(database, matching.memory_id, trace_id=new_id("trace"))
    assert core.served(database) is None

    unrelated = _write_memory(database, "preference.tea", "jasmine tea")
    core.user_edit(database, "- Something entirely different", trace_id=new_id("trace"))
    before = core.served(database)
    memories.delete(database, unrelated.memory_id, trace_id=new_id("trace"))
    assert core.served(database) == before


def test_stale_pending_candidate_does_not_block_review_or_consolidation(database):
    core.user_edit(database, "served v1", trace_id=new_id("trace"))
    stale_pending = core.write(
        database,
        content="held candidate",
        diff=None,
        created_by="consolidation",
        pending_review=True,
        trace_id=new_id("trace"),
    )
    core.user_edit(database, "served v3 supersedes the candidate", trace_id=new_id("trace"))

    assert core.pending(database) is None
    with pytest.raises(LookupError):
        core.approve(database, trace_id=new_id("trace"))
    assert stale_pending.version < core.served(database).version

    for _ in range(3):
        sessions.create(database)
    scheduled = jobs.schedule_maintenance(
        database, recent_turn_budget=8000, consolidation_trigger_sessions=3
    )
    assert scheduled == 1
    assert [job.kind for job in jobs.list_all(database)] == ["consolidate"]


def test_same_transaction_enqueues_claim_in_insertion_order(database, monkeypatch):
    from harness.store import jobs as jobs_module

    monkeypatch.setattr(jobs_module, "utc_now", lambda: "2026-07-11T00:00:00.000000Z")
    with db.transaction(database) as connection:
        first = jobs.enqueue_in_transaction(connection, kind="summarize", payload={})
        second = jobs.enqueue_in_transaction(connection, kind="consolidate", payload={})
    monkeypatch.undo()

    assert jobs.claim_next(database, kinds={"summarize", "consolidate"}).job_id == first
    assert jobs.claim_next(database, kinds={"summarize", "consolidate"}).job_id == second
