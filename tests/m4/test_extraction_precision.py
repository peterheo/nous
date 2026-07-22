"""Amendment 2026-07-11: deterministic extraction-precision filters (§6.4 steps 0/1a/1b)."""

from __future__ import annotations

import pytest

from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory.extraction import (
    EXTRACTION_GUIDANCE,
    EXTRACTION_MAX_OUTPUT_TOKENS,
    EXTRACTION_PROMPT,
    EXTRACTION_SCHEMA_NAME,
    extract_turn,
)
from harness.store import db, memories, sessions


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _commit(database, user: str, assistant: str = "ack"):
    session = sessions.create(database)
    commit = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content=user,
        assistant_content=assistant,
        trace_id=new_id("trace"),
    )
    return session, commit


async def _extract(database, fake, session, commit):
    return await extract_turn(
        database,
        fake,
        user_turn_id=commit.user_turn.turn_id,
        assistant_turn_id=commit.assistant_turn.turn_id,
        trace_id=new_id("trace"),
        session_id=session.session_id,
        source_event_id=commit.event_id,
    )


def _candidate(subject: str, value: str, span: str) -> dict[str, str]:
    return {
        "subject_key": subject,
        "value": value,
        "type": "semantic",
        "confidence": "explicit",
        "source_span": span,
        "evidence_kind": "statement",
        "sensitivity": "personal",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "smalltalk", ["thanks", "hello there", "okay please continue", "hi", "hello hello"]
)
async def test_transient_turn_skips_the_model_call_entirely(database, smalltalk):
    session, commit = _commit(database, smalltalk, "You're welcome!")
    fake = FakeLLM()  # no canned response: a model call would raise

    result = await _extract(database, fake, session, commit)

    assert result.skipped_transient_turn == 1
    assert fake.structured_calls == []
    assert memories.list_current(database) == []


@pytest.mark.asyncio
async def test_bare_secret_smalltalk_turn_stores_nothing(database):
    session, commit = _commit(database, "AKIAIOSFODNN7EXAMPLE")
    fake = FakeLLM()

    result = await _extract(database, fake, session, commit)

    assert result.skipped_transient_turn == 1
    assert memories.list_current(database) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "span",
    [
        "What kind of tea do I like?",  # question mark inside the span
        "kind of tea do I like",  # terminator after the span is '?'
    ],
)
async def test_question_span_cannot_become_provenance(database, span):
    session, commit = _commit(database, "What kind of tea do I like?", "Jasmine tea.")
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {"memories": [_candidate("preference.tea", "Jasmine tea", span)]},
    )

    result = await _extract(database, fake, session, commit)

    assert result.rejected_interrogative == 1
    assert result.written == 0
    assert memories.list_current(database) == []


@pytest.mark.asyncio
async def test_statement_before_question_remains_valid_provenance(database):
    statement = "I live in Falls Church, Virginia."
    session, commit = _commit(
        database,
        f"My wife wants to take a trip. {statement} Where should we go?",
        "Here are several options.",
    )
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {"memories": [_candidate("profile.home_city", "Falls Church, Virginia", statement)]},
    )

    result = await _extract(database, fake, session, commit)

    assert result.written == 1
    assert result.rejected_interrogative == 0
    assert [(memory.subject_key, memory.value) for memory in memories.list_current(database)] == [
        ("profile.home_city", "Falls Church, Virginia")
    ]


@pytest.mark.asyncio
async def test_unpunctuated_interrogative_lead_is_rejected(database):
    session, commit = _commit(database, "which tea do I actually prefer", "Jasmine.")
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                _candidate("preference.tea", "prefer tea", "which tea do I actually prefer")
            ]
        },
    )

    result = await _extract(database, fake, session, commit)

    assert result.rejected_interrogative == 1
    assert memories.list_current(database) == []


@pytest.mark.asyncio
async def test_value_sharing_no_token_with_span_is_rejected(database):
    session, commit = _commit(
        database, "I told you my beverage preference before.", "It is jasmine tea."
    )
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                # Value echoes the assistant reply; span is genuinely verbatim
                # user text but supports none of the value's content.
                _candidate("preference.tea", "Jasmine tea", "my beverage preference")
            ]
        },
    )

    result = await _extract(database, fake, session, commit)

    assert result.rejected_no_overlap == 1
    assert result.written == 0
    assert memories.list_current(database) == []


@pytest.mark.asyncio
async def test_declarative_fact_still_extracts_and_prompt_carries_guidance(database):
    session, commit = _commit(database, "My favorite tea is jasmine tea.", "Noted.")
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                _candidate("preference.tea", "Favorite tea is jasmine", "favorite tea is jasmine")
            ]
        },
    )

    result = await _extract(database, fake, session, commit)

    assert result.written == 1
    assert [memory.value for memory in memories.list_current(database)] == [
        "Favorite tea is jasmine"
    ]
    system_prompt = fake.structured_calls[0][1][0]["content"]
    assert system_prompt.startswith(EXTRACTION_PROMPT)
    assert EXTRACTION_GUIDANCE in system_prompt
    # Extraction must request its own output budget: the 300-token control
    # default truncates fact-dense turns mid-JSON (observed live).
    assert fake.structured_max_tokens == [EXTRACTION_MAX_OUTPUT_TOKENS]
