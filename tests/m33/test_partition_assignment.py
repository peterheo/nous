"""M33 acceptance: partition assignment via the control call with the conservative default."""

from __future__ import annotations

import pytest

from harness.config import LifecycleSettings
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory.extraction import (
    EXTRACTION_GUIDANCE,
    EXTRACTION_PROMPT,
    EXTRACTION_SCHEMA,
    EXTRACTION_SCHEMA_NAME,
    build_extraction_messages,
    extract_user_interaction,
    extraction_schema,
)
from harness.memory.lifecycle import assign_partition
from harness.store import db, memories, sessions

ENABLED = LifecycleSettings(enabled=True)


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


class TestAssignPartition:
    def test_model_enum_fills_the_residue(self):
        assert assign_partition("work", session_partition="personal", settings=ENABLED) == "work"

    def test_uncertainty_resolves_to_the_configured_default(self):
        assert assign_partition(None, session_partition="personal", settings=ENABLED) == "personal"
        assert (
            assign_partition("secret", session_partition="personal", settings=ENABLED) == "personal"
        )
        # An undeclared session is one sitting at the configured default.
        assert (
            assign_partition(
                None,
                session_partition="work",
                settings=LifecycleSettings(enabled=True, partition_default="work"),
            )
            == "work"
        )

    def test_operator_session_context_wins_over_the_model(self):
        # The session partition is operator-set (§6.4); the model never
        # overrides the operator's declared context.
        assert assign_partition("personal", session_partition="work", settings=ENABLED) == "work"

    def test_disabled_lifecycle_always_yields_the_default(self):
        disabled = LifecycleSettings()
        assert assign_partition("work", session_partition="work", settings=disabled) == "personal"


def test_extraction_schema_gains_exactly_one_partition_field():
    schema = extraction_schema(lifecycle_enabled=True)
    item = schema["properties"]["memories"]["items"]
    assert item["properties"]["partition"] == {"type": "string", "enum": ["personal", "work"]}
    assert "partition" in item["required"]
    # Disabled surface carries no trace of it.
    assert extraction_schema(lifecycle_enabled=False) == EXTRACTION_SCHEMA
    assert "partition" not in str(EXTRACTION_SCHEMA)
    assert "partition" not in EXTRACTION_PROMPT
    assert "partition" not in EXTRACTION_GUIDANCE
    messages = build_extraction_messages("I moved to Reston", source_kind="chat_turn")
    assert "partition" not in messages[0]["content"]


async def test_extraction_stores_the_model_partition_when_enabled(database):
    fake = FakeLLM(dimension=8)
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                {
                    "subject_key": "project.atlas",
                    "value": "leads the Atlas migration",
                    "type": "semantic",
                    "confidence": "explicit",
                    "source_span": "I lead the Atlas migration",
                    "evidence_kind": "statement",
                    "sensitivity": "personal",
                    "validity_class": "durable",
                    "partition": "work",
                }
            ]
        },
    )
    result = await extract_user_interaction(
        database,
        fake,
        user_content="I lead the Atlas migration",
        source_kind="chat_turn",
        trace_id=new_id("trace"),
        session_id=None,
        source_event_id=None,
        lifecycle=ENABLED,
    )
    assert result.written == 1
    (memory,) = memories.search_current(database, partition="work")
    assert memory.subject_key == "project.atlas"


async def test_extraction_defaults_partition_when_the_model_omits_it(database):
    fake = FakeLLM(dimension=8)
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                {
                    "subject_key": "profile.city",
                    "value": "lives in Falls Church",
                    "type": "semantic",
                    "confidence": "explicit",
                    "source_span": "I live in Falls Church",
                    "evidence_kind": "statement",
                    "sensitivity": "personal",
                }
            ]
        },
    )
    await extract_user_interaction(
        database,
        fake,
        user_content="I live in Falls Church",
        source_kind="chat_turn",
        trace_id=new_id("trace"),
        session_id=None,
        source_event_id=None,
        lifecycle=ENABLED,
    )
    (memory,) = memories.search_current(database)
    assert memory.partition == "personal"


async def test_extraction_in_a_work_session_files_the_fact_as_work(database):
    session = sessions.create(database)
    sessions.set_partition(database, session.session_id, "work", trace_id=new_id("trace"))
    fake = FakeLLM(dimension=8)
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                {
                    "subject_key": "profile.desk",
                    "value": "sits on the fourth floor",
                    "type": "semantic",
                    "confidence": "explicit",
                    "source_span": "I sit on the fourth floor",
                    "evidence_kind": "statement",
                    "sensitivity": "personal",
                    "validity_class": "durable",
                    "partition": "personal",
                }
            ]
        },
    )
    await extract_user_interaction(
        database,
        fake,
        user_content="I sit on the fourth floor",
        source_kind="chat_turn",
        trace_id=new_id("trace"),
        session_id=session.session_id,
        source_event_id=None,
        lifecycle=ENABLED,
    )
    (memory,) = memories.search_current(database, partition="work")
    assert memory.subject_key == "profile.desk"


async def test_disabled_lifecycle_writes_only_default_partitions(database):
    fake = FakeLLM(dimension=8)
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                {
                    "subject_key": "project.atlas",
                    "value": "leads the Atlas migration",
                    "type": "semantic",
                    "confidence": "explicit",
                    "source_span": "I lead the Atlas migration",
                    "evidence_kind": "statement",
                    "sensitivity": "personal",
                    "partition": "work",
                }
            ]
        },
    )
    await extract_user_interaction(
        database,
        fake,
        user_content="I lead the Atlas migration",
        source_kind="chat_turn",
        trace_id=new_id("trace"),
        session_id=None,
        source_event_id=None,
        lifecycle=LifecycleSettings(),
    )
    (memory,) = memories.search_current(database)
    assert memory.partition == "personal"
