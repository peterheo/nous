"""M31 acceptance: stale rows are provably absent from default retrieval and context."""

from __future__ import annotations

import pytest

from harness.config import ContextSettings, MemorySettings
from harness.context.assemble import ContextItem, assemble
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory import lifecycle, retrieval
from harness.store import db, memories

PAST = "2026-07-01T00:00:00Z"
NOW = "2026-07-24T12:00:00Z"


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


async def _embed(database, fake, memory):
    embedding = await fake.embed(memory.value)
    memories.write_embedding(database, memory.memory_id, embedding, dimension=8)


def _write(database, subject, value, *, lifecycle_valid_until=None, validity_class="durable"):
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


async def test_stale_rows_absent_from_search_and_context(database):
    fake = FakeLLM(dimension=8)
    stale = _write(
        database,
        "plan.sublet",
        "subletting the Falls Church apartment",
        lifecycle_valid_until=PAST,
        validity_class="volatile",
    )
    current = _write(database, "profile.city", "lives in Falls Church")
    await _embed(database, fake, stale)
    await _embed(database, fake, current)

    lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW)

    found = await retrieval.search(
        database,
        fake,
        queries=["Falls Church apartment"],
        settings=MemorySettings(),
        token_budget=800,
    )
    found_ids = {item.memory.memory_id for item in found}
    assert current.memory_id in found_ids
    assert stale.memory_id not in found_ids

    # And absent from an assembled context built from that retrieval.
    items = [
        ContextItem(
            kind="retrieved_memory",
            source_id=item.memory.memory_id,
            content=retrieval.context_content(database, item.memory),
        )
        for item in found
    ]
    assembled = assemble(
        settings=ContextSettings(),
        system_prompt="policy",
        current_request="where is my apartment?",
        retrieved_memories=items,
    )
    text = "\n".join(message["content"] for message in assembled)
    assert "subletting" not in text
    assert "lives in Falls Church" in text


async def test_select_injected_skips_non_active_rows(database):
    stale = _write(
        database,
        "plan.sublet",
        "subletting the apartment",
        lifecycle_valid_until=PAST,
        validity_class="volatile",
    )
    lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW)
    refreshed = memories.get(database, stale.memory_id)
    assert refreshed.lifecycle_status == "stale"
    selected = retrieval.select_injected(
        [retrieval.ScoredMemory(refreshed, 1.0)], token_budget=800, max_injected=8
    )
    assert selected == []


def test_stale_rows_remain_queryable_by_operator(database):
    stale = _write(
        database,
        "plan.sublet",
        "subletting the apartment",
        lifecycle_valid_until=PAST,
        validity_class="volatile",
    )
    keep = _write(database, "profile.city", "lives in Falls Church")
    lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW)

    default_ids = {memory.memory_id for memory in memories.search_current(database)}
    assert keep.memory_id in default_ids
    assert stale.memory_id not in default_ids

    stale_ids = {
        memory.memory_id for memory in memories.search_current(database, lifecycle_status="stale")
    }
    assert stale_ids == {stale.memory_id}

    all_ids = {
        memory.memory_id for memory in memories.search_current(database, lifecycle_status="all")
    }
    assert {stale.memory_id, keep.memory_id} <= all_ids


def test_stale_rows_excluded_from_core_eligibility(database):
    stale = _write(
        database,
        "plan.sublet",
        "subletting the apartment",
        lifecycle_valid_until=PAST,
        validity_class="volatile",
    )
    lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW)
    eligible = {memory.memory_id for memory in memories.list_core_eligible(database)}
    assert stale.memory_id not in eligible


def test_expiry_report_counts_by_class_and_status(database):
    _write(
        database,
        "plan.sublet",
        "subletting the apartment",
        lifecycle_valid_until=PAST,
        validity_class="volatile",
    )
    _write(
        database,
        "plan.rotation",
        "payments team rotation",
        lifecycle_valid_until="2026-07-30T00:00:00Z",
        validity_class="volatile",
    )
    _write(database, "profile.city", "lives in Falls Church")
    lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW)

    report = lifecycle.expiry_report(database, now=NOW)
    assert report["counts"]["durable"]["active"] == 1
    assert report["counts"]["volatile"]["active"] == 1
    assert report["counts"]["volatile"]["stale"] == 1
    assert report["due_within_30_days"] == 1
    # The report is shape-only: ids, classes, and counts, never content.
    assert "subletting" not in str(report)
