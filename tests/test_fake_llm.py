from __future__ import annotations

import pytest

from harness.llm.client import StructuredOutputError
from harness.llm.fake import FakeLLM

MESSAGES = [{"role": "user", "content": "choose the next action"}]
SCHEMA = {"type": "object"}


@pytest.mark.asyncio
async def test_structured_sequence_returns_responses_in_order_and_detects_extra_calls():
    fake = FakeLLM()
    fake.add_structured_sequence(
        "decision",
        [
            {"decision": "call_tool", "tool_id": "read_file"},
            {"decision": "complete_step", "step_id": "step_deadbeef"},
            {"decision": "finish", "summary": "done"},
        ],
    )

    decisions = [
        await fake.chat_structured(MESSAGES, schema_name="decision", schema=SCHEMA)
        for _ in range(3)
    ]

    assert [decision["decision"] for decision in decisions] == [
        "call_tool",
        "complete_step",
        "finish",
    ]
    with pytest.raises(AssertionError, match="responses exhausted"):
        await fake.chat_structured(MESSAGES, schema_name="decision", schema=SCHEMA)
    assert len(fake.structured_calls) == 4


@pytest.mark.asyncio
async def test_structured_sequence_can_script_one_failure_then_a_successful_repair():
    fake = FakeLLM()
    fake.queue_structured_failure("decision", "invalid first decision")
    fake.queue_structured("decision", {"decision": "ask_user", "message": "Which file?"})

    with pytest.raises(StructuredOutputError, match="invalid first decision"):
        await fake.chat_structured(MESSAGES, schema_name="decision", schema=SCHEMA)

    repaired = await fake.chat_structured(MESSAGES, schema_name="decision", schema=SCHEMA)

    assert repaired == {"decision": "ask_user", "message": "Which file?"}


@pytest.mark.asyncio
async def test_legacy_single_response_canning_remains_repeatable():
    fake = FakeLLM()
    response = {"memories": []}
    fake.add_structured("memory_extraction", response)

    first = await fake.chat_structured(MESSAGES, schema_name="memory_extraction", schema=SCHEMA)
    second = await fake.chat_structured(MESSAGES, schema_name="memory_extraction", schema=SCHEMA)

    assert first == response
    assert second == response
