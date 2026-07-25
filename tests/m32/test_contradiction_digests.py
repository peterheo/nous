"""M32 acceptance: deterministic detection, binary confirmation, capped digests."""

from __future__ import annotations

import hashlib

import pytest

from harness.config import IngestSettings, LifecycleSettings
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory import consolidate
from harness.memory.contradiction import (
    CONTRADICTION_SCHEMA_NAME,
    detect_and_digest,
)
from harness.store import contradictions, db, events, memories
from harness.store import ingest as ingest_store

ENABLED = LifecycleSettings(enabled=True)


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _ingest_item(database, *, content: str = "external content", name: str = "docs"):
    existing = {source.name for source in ingest_store.list_sources(database)}
    if name not in existing:
        ingest_store.create_source(
            database,
            name=name,
            transport="mcp",
            transport_ref=f"{name}-server",
            purpose=f"Read chosen {name} data",
            tool_allowlist=("get_contents",),
            schedule_id=None,
            sensitivity_default="personal",
            trace_id="trace_source",
        )
    source = next(s for s in ingest_store.list_sources(database) if s.name == name)
    item = ingest_store.record_item(
        database,
        source_id=source.source_id,
        content_hash=hashlib.sha256(content.encode()).hexdigest(),
        external_ref=f"ref:{content}",
        seen_at="2026-07-19T12:00:00Z",
    ).item
    return item.item_id


def _human(database, subject, value):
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
    )
    assert result.memory is not None
    return result.memory


def _parallel_external(database, subject, value, *, content=None):
    """The Phase 7 shape: a contained external row parallel to a human fact."""
    item_id = _ingest_item(database, content=content or value)
    with db.transaction(database) as connection:
        result = memories.write_external_candidate_in_transaction(
            connection,
            subject_key=subject,
            value=value,
            memory_type="semantic",
            source_type="external_document",
            source_span=value,
            ingest_item_id=item_id,
            sensitivity="personal",
            trace_id=new_id("trace"),
            session_id=None,
        )
    assert result.status == "contradiction"
    assert result.memory is not None
    return result.memory


def _confirming_fake():
    fake = FakeLLM(dimension=8)
    fake.add_structured(CONTRADICTION_SCHEMA_NAME, {"contradiction": True})
    return fake


def test_pair_candidates_are_deterministic_same_subject_rows(database):
    human = _human(database, "profile.gym", "gym on Mondays")
    external = _parallel_external(database, "profile.gym", "gym on Fridays")
    _human(database, "profile.city", "lives in Falls Church")

    pairs = contradictions.pair_candidates(database, limit=10)
    assert [(a.memory_id, b.memory_id) for a, b in pairs] == [(human.memory_id, external.memory_id)]


async def test_confirmed_pairs_land_in_open_digest_with_events(database):
    human = _human(database, "profile.gym", "gym on Mondays")
    external = _parallel_external(database, "profile.gym", "gym on Fridays")
    fake = _confirming_fake()

    recorded = await detect_and_digest(database, fake, settings=ENABLED, trace_id="trace_c")
    assert recorded == 1

    (digest,) = contradictions.list_digests(database)
    assert digest.status == "open"
    (item,) = contradictions.list_items(database, digest.digest_id)
    assert (item.memory_id_a, item.memory_id_b) == (human.memory_id, external.memory_id)
    assert item.resolution is None

    types = [event.type for event in events.list_events(database)]
    assert "contradiction_digest_opened" in types
    assert "contradiction_detected" in types

    # The model saw exactly one deterministically-generated pair, binary out.
    schema_name, messages = fake.structured_calls[-1]
    assert schema_name == CONTRADICTION_SCHEMA_NAME
    assert "gym on Mondays" in messages[-1]["content"]

    # Idempotent: an already-digested pair is never re-detected.
    assert await detect_and_digest(database, fake, settings=ENABLED, trace_id="t") == 0


async def test_unconfirmed_and_failed_calls_record_nothing(database):
    _human(database, "profile.gym", "gym on Mondays")
    _parallel_external(database, "profile.gym", "gym on Fridays")

    denying = FakeLLM(dimension=8)
    denying.add_structured(CONTRADICTION_SCHEMA_NAME, {"contradiction": False})
    assert await detect_and_digest(database, denying, settings=ENABLED, trace_id="t") == 0

    failing = FakeLLM(dimension=8)
    failing.queue_structured_failure(CONTRADICTION_SCHEMA_NAME)
    # Conservative default: a failed confirmation records nothing.
    assert await detect_and_digest(database, failing, settings=ENABLED, trace_id="t") == 0
    assert contradictions.list_digests(database) == []


async def test_digest_cap_bounds_items_per_open_digest(database):
    for index in range(3):
        subject = f"profile.slot{index}"
        _human(database, subject, f"human value {index}")
        _parallel_external(database, subject, f"external value {index}")

    capped = LifecycleSettings(enabled=True, digest_max_items=2)
    fake = _confirming_fake()
    recorded = await detect_and_digest(database, fake, settings=capped, trace_id="t")
    assert recorded == 2

    (digest,) = contradictions.list_digests(database)
    assert len(contradictions.list_items(database, digest.digest_id)) == 2


async def test_disabled_lifecycle_detects_nothing(database):
    _human(database, "profile.gym", "gym on Mondays")
    _parallel_external(database, "profile.gym", "gym on Fridays")
    fake = _confirming_fake()
    recorded = await detect_and_digest(database, fake, settings=LifecycleSettings(), trace_id="t")
    assert recorded == 0
    assert fake.structured_calls == []
    assert contradictions.list_digests(database) == []


async def test_consolidation_pass_runs_detection_when_enabled(database):
    _human(database, "profile.gym", "gym on Mondays")
    _parallel_external(database, "profile.gym", "gym on Fridays")
    fake = _confirming_fake()
    fake.add_chat("CURRENT MEMORIES", "core digest")

    await consolidate.run(
        database,
        fake,
        token_budget=1500,
        large_diff_fraction=0.30,
        trace_id="trace_consolidate",
        lifecycle=ENABLED,
    )
    (digest,) = contradictions.list_digests(database)
    assert len(contradictions.list_items(database, digest.digest_id)) == 1


async def test_ingestion_pass_runs_detection_when_enabled(database, tmp_path):
    from harness.ingest import pipeline
    from tests.m28.test_ingest_pipeline import _candidate, _completed_action, _source

    _source(database)
    _human(database, "calendar.dentist", "Dentist on Monday at 10")
    action = _completed_action(
        database,
        [
            {
                "external_ref": "event:1",
                "content": "Dentist at 11",
                "seen_at": "2026-07-19T12:00:00Z",
            }
        ],
    )
    fake = FakeLLM(dimension=8)
    fake.add_structured(
        pipeline.INGEST_EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                _candidate(subject="calendar.dentist", value="Dentist at 11", span="Dentist at 11")
            ]
        },
    )
    fake.add_structured(CONTRADICTION_SCHEMA_NAME, {"contradiction": True})

    await pipeline.run_for_action(
        database,
        fake,
        action_id=action.action_id,
        settings=IngestSettings(enabled=True),
        trace_id="trace_ingest",
        lifecycle=ENABLED,
    )
    (digest,) = contradictions.list_digests(database)
    (item,) = contradictions.list_items(database, digest.digest_id)
    assert item.resolution is None
