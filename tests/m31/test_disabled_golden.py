"""M31 acceptance: master switch off means zero behavior change (golden comparison)."""

from __future__ import annotations

import pytest

from harness.config import LifecycleSettings, MemorySettings, Settings
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory import retrieval
from harness.memory.extraction import (
    EXTRACTION_GUIDANCE,
    EXTRACTION_PROMPT,
    EXTRACTION_SCHEMA,
    build_extraction_messages,
    extraction_schema,
)
from harness.store import db, jobs, memories

PAST = "2026-07-01T00:00:00Z"


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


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


def test_lifecycle_defaults_ship_dormant():
    settings = LifecycleSettings()
    assert settings.enabled is False
    assert settings.default_validity_class == "durable"
    assert settings.volatile_horizon_days == 30
    assert settings.seasonal_horizon_days == 180
    assert settings.staleness_halflife_days == 90
    assert settings.digest_max_items == 20
    assert settings.partition_default == "personal"
    assert Settings().lifecycle == settings


async def test_past_due_rows_stay_retrieved_while_disabled(database):
    """Without the sweep no row ever leaves 'active', so retrieval is unchanged."""
    fake = FakeLLM(dimension=8)
    past_due = _write(
        database,
        "plan.sublet",
        "subletting the Falls Church apartment",
        lifecycle_valid_until=PAST,
        validity_class="volatile",
    )
    embedding = await fake.embed(past_due.value)
    memories.write_embedding(database, past_due.memory_id, embedding, dimension=8)

    found = await retrieval.search(
        database,
        fake,
        queries=["Falls Church apartment"],
        settings=MemorySettings(),
        token_budget=800,
    )
    assert past_due.memory_id in {item.memory.memory_id for item in found}
    assert memories.get(database, past_due.memory_id).lifecycle_status == "active"

    listed = {memory.memory_id for memory in memories.search_current(database)}
    assert past_due.memory_id in listed


def test_no_sweep_job_while_disabled(database):
    _write(
        database,
        "plan.sublet",
        "subletting the apartment",
        lifecycle_valid_until=PAST,
        validity_class="volatile",
    )
    jobs.schedule_maintenance(
        database,
        recent_turn_budget=8000,
        consolidation_trigger_sessions=3,
        lifecycle_enabled=False,
    )
    assert [job for job in jobs.list_all(database) if job.kind == "lifecycle_sweep"] == []


def test_disabled_extraction_surface_is_byte_identical():
    """The control call's schema, prompt, and messages carry no lifecycle trace."""
    assert extraction_schema(lifecycle_enabled=False) == EXTRACTION_SCHEMA
    assert "validity" not in str(EXTRACTION_SCHEMA)
    assert "validity" not in EXTRACTION_PROMPT
    assert "validity" not in EXTRACTION_GUIDANCE
    messages = build_extraction_messages(
        "I moved to Reston", source_kind="chat_turn", context_content="ack"
    )
    expected_system = f"{EXTRACTION_PROMPT}\n\n{EXTRACTION_GUIDANCE}"
    assert messages[0] == {"role": "system", "content": expected_system}
    assert "validity" not in messages[1]["content"]


def test_default_write_path_stores_shipped_defaults(database):
    memory = _write(database, "profile.city", "lives in Falls Church")
    assert memory.validity_class == "durable"
    assert memory.lifecycle_valid_until is None
    assert memory.lifecycle_status == "active"
    assert memory.partition == "personal"
