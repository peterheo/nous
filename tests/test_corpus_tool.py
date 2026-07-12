"""Corpus harvest tooling: candidate resolution, dedup, validated appends."""

from __future__ import annotations

import pytest

from harness.eval.corpus import (
    append_corpus_line,
    candidates,
    load_harvested,
    record_harvest,
)
from harness.eval.golden import load_facts
from harness.ids import new_id
from harness.store import db, memories, sessions


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _write_memory(database, subject, value, *, source_span=None, source_event_id=None):
    return memories.write_candidate(
        database,
        subject_key=subject,
        value=value,
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span=source_span if source_span is not None else value,
        source_event_id=source_event_id,
        trace_id=new_id("trace"),
        session_id=None,
    ).memory


def test_candidates_resolve_the_originating_user_turn(database):
    session = sessions.create(database)
    commit = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="I moved to Brooklyn last month.",
        assistant_content="Noted.",
        trace_id=new_id("trace"),
    )
    extracted = _write_memory(
        database,
        "profile.location",
        "Brooklyn",
        source_span="I moved to Brooklyn last month.",
        source_event_id=commit.event_id,
    )
    manual = _write_memory(database, "preference.tea", "jasmine tea")
    _write_memory(database, "golden.fact_001", "seeded fixture row")

    found = candidates(database, harvested=set())

    by_id = {candidate.memory.memory_id: candidate for candidate in found}
    assert set(by_id) == {extracted.memory_id, manual.memory_id}
    assert by_id[extracted.memory_id].source_turn == "I moved to Brooklyn last month."
    assert by_id[manual.memory_id].source_turn == "jasmine tea"


def test_harvested_ids_are_excluded_whatever_their_status(database, tmp_path):
    kept = _write_memory(database, "profile.city", "Lives in Lisbon")
    skipped = _write_memory(database, "profile.pet", "Dog named Pixel")
    log = tmp_path / "harvested.jsonl"
    record_harvest(log, skipped.memory_id, "skipped")

    found = candidates(database, load_harvested(log))

    assert [candidate.memory.memory_id for candidate in found] == [kept.memory_id]
    record_harvest(log, kept.memory_id, "accepted")
    assert candidates(database, load_harvested(log)) == []


def test_append_corpus_line_round_trips_and_rejects_empty_fields(tmp_path):
    path = tmp_path / "facts_user.jsonl"
    append_corpus_line(
        path,
        fact="My sister is named Claire",
        source_turn="My sister is named Claire.",
        probe="what do I call my sibling",
    )

    facts = load_facts(path)
    assert len(facts) == 1
    assert facts[0].probe == "what do I call my sibling"

    with pytest.raises(ValueError, match="empty probe"):
        append_corpus_line(path, fact="x", source_turn="y", probe="   ")
    with pytest.raises(ValueError, match="empty fact"):
        append_corpus_line(path, fact="", source_turn="y", probe="z")
    assert len(load_facts(path)) == 1
