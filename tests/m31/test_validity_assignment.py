"""M31 acceptance: rules-first validity assignment through schema-constrained extraction."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from harness.config import LifecycleSettings
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory.extraction import (
    EXTRACTION_SCHEMA,
    EXTRACTION_SCHEMA_NAME,
    build_extraction_messages,
    extract_user_interaction,
    extraction_schema,
)
from harness.memory.lifecycle import assign_validity
from harness.store import db, memories

NOW = datetime(2026, 7, 24, 12, 0, 0, tzinfo=UTC)
ENABLED = LifecycleSettings(enabled=True)
DISABLED = LifecycleSettings()


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _candidate(span: str, value: str | None = None, **extra: str) -> dict[str, str]:
    return {
        "subject_key": "profile.plan",
        "value": value or span,
        "type": "semantic",
        "confidence": "explicit",
        "source_span": span,
        "evidence_kind": "statement",
        "sensitivity": "personal",
        **extra,
    }


async def _extract(database, fake, content, *, lifecycle):
    return await extract_user_interaction(
        database,
        fake,
        user_content=content,
        source_kind="chat_turn",
        trace_id=new_id("trace"),
        session_id=None,
        source_event_id=None,
        lifecycle=lifecycle,
    )


class TestDeterministicRules:
    def test_explicit_iso_date_sets_horizon(self):
        result = assign_validity(
            "I'm on the temporary team until 2026-08-15", settings=ENABLED, now=NOW
        )
        assert result.deterministic
        assert result.lifecycle_valid_until == "2026-08-15T23:59:59Z"
        assert result.validity_class == "volatile"  # 22 days <= 30-day horizon

    def test_explicit_month_name_sets_horizon(self):
        result = assign_validity(
            "I'm renting this place until March 2027", settings=ENABLED, now=NOW
        )
        assert result.deterministic
        assert result.validity_class == "seasonal"
        assert result.lifecycle_valid_until is not None
        assert result.lifecycle_valid_until.startswith("2027-03")

    def test_duration_phrase_sets_horizon(self):
        result = assign_validity(
            "I'm covering for Dana for the next 2 weeks", settings=ENABLED, now=NOW
        )
        assert result.deterministic
        assert result.validity_class == "volatile"
        assert result.lifecycle_valid_until == "2026-08-07T12:00:00Z"

    def test_no_signal_is_not_deterministic(self):
        result = assign_validity("I work at Capital One", settings=ENABLED, now=NOW)
        assert not result.deterministic
        assert result.validity_class == "durable"
        assert result.lifecycle_valid_until is None

    def test_model_class_fills_ambiguous_residue(self):
        result = assign_validity(
            "I work at Capital One", settings=ENABLED, now=NOW, model_class="seasonal"
        )
        assert not result.deterministic
        assert result.validity_class == "seasonal"
        assert result.lifecycle_valid_until == "2027-01-20T12:00:00Z"  # now + 180d

    def test_invalid_model_class_resolves_to_durable(self):
        result = assign_validity(
            "I work at Capital One", settings=ENABLED, now=NOW, model_class="forever"
        )
        assert result.validity_class == "durable"
        assert result.lifecycle_valid_until is None

    def test_user_stated_date_wins_over_model_class(self):
        result = assign_validity(
            "until 2026-08-01 I'm at the client site",
            settings=ENABLED,
            now=NOW,
            model_class="durable",
        )
        assert result.deterministic
        assert result.validity_class == "volatile"
        assert result.lifecycle_valid_until == "2026-08-01T23:59:59Z"

    def test_past_dates_are_ignored(self):
        result = assign_validity("I lived there until 2019", settings=ENABLED, now=NOW)
        assert not result.deterministic
        assert result.validity_class == "durable"
        assert result.lifecycle_valid_until is None


class TestSchemaAndMessages:
    def test_enabled_schema_adds_exactly_one_enum_field(self):
        enabled = extraction_schema(lifecycle_enabled=True)
        item = enabled["properties"]["memories"]["items"]
        assert item["properties"]["validity_class"] == {
            "type": "string",
            "enum": ["durable", "seasonal", "volatile"],
        }
        assert "validity_class" in item["required"]

    def test_disabled_schema_and_messages_are_byte_identical(self):
        assert extraction_schema(lifecycle_enabled=False) == EXTRACTION_SCHEMA
        assert "validity_class" not in str(EXTRACTION_SCHEMA)
        baseline = build_extraction_messages("I moved to Reston", source_kind="chat_turn")
        assert baseline == build_extraction_messages(
            "I moved to Reston", source_kind="chat_turn", lifecycle_enabled=False
        )
        enabled = build_extraction_messages(
            "I moved to Reston", source_kind="chat_turn", lifecycle_enabled=True
        )
        assert enabled != baseline
        assert "validity_class" in enabled[0]["content"]


class TestExtractionFlow:
    async def test_model_enum_assigns_class_and_horizon(self, database):
        fake = FakeLLM(dimension=8)
        span = "I'm doing a rotation on the payments team"
        fake.add_structured(
            EXTRACTION_SCHEMA_NAME,
            {"memories": [_candidate(span, validity_class="volatile")]},
        )
        result = await _extract(database, fake, span, lifecycle=ENABLED)
        assert result.written == 1
        (memory,) = memories.list_current(database)
        assert memory.validity_class == "volatile"
        assert memory.lifecycle_valid_until is not None
        assert memory.lifecycle_status == "active"
        # The enabled schema reached the model.
        schema_name, _messages = fake.structured_calls[0]
        assert schema_name == EXTRACTION_SCHEMA_NAME

    async def test_user_stated_date_overrides_model_durable(self, database):
        fake = FakeLLM(dimension=8)
        span = "I'm subletting my apartment until 2026-08-20"
        fake.add_structured(
            EXTRACTION_SCHEMA_NAME,
            {"memories": [_candidate(span, validity_class="durable")]},
        )
        result = await _extract(database, fake, span, lifecycle=ENABLED)
        assert result.written == 1
        (memory,) = memories.list_current(database)
        assert memory.validity_class == "volatile"
        assert memory.lifecycle_valid_until == "2026-08-20T23:59:59Z"

    async def test_missing_model_class_resolves_to_durable(self, database):
        fake = FakeLLM(dimension=8)
        span = "My sister's name is Mira"
        fake.add_structured(EXTRACTION_SCHEMA_NAME, {"memories": [_candidate(span)]})
        result = await _extract(database, fake, span, lifecycle=ENABLED)
        assert result.written == 1
        (memory,) = memories.list_current(database)
        assert memory.validity_class == "durable"
        assert memory.lifecycle_valid_until is None

    async def test_disabled_lifecycle_writes_defaults_only(self, database):
        fake = FakeLLM(dimension=8)
        span = "I'm on call until 2026-08-01"
        fake.add_structured(
            EXTRACTION_SCHEMA_NAME,
            {"memories": [_candidate(span)]},
        )
        result = await _extract(database, fake, span, lifecycle=DISABLED)
        assert result.written == 1
        (memory,) = memories.list_current(database)
        assert memory.validity_class == "durable"
        assert memory.lifecycle_valid_until is None
        assert memory.lifecycle_status == "active"
        assert memory.partition == "personal"
