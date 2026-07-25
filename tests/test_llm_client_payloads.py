"""LLMClient request payloads: structured calls are deterministic and budgeted."""

from __future__ import annotations

import pytest

from harness.config import EmbeddingSettings, LLMSettings
from harness.llm.client import LLMClient, StructuredOutputError, TruncatedOutputError


@pytest.fixture
def captured(monkeypatch):
    calls: list[dict] = []

    async def fake_post(base_url, path, payload, timeout, **kwargs):
        calls.append(payload)
        return {"choices": [{"message": {"content": "{}"}}]}

    monkeypatch.setattr(LLMClient, "_post", staticmethod(fake_post))
    return calls


@pytest.mark.asyncio
async def test_structured_calls_are_greedy_with_control_budget(captured):
    client = LLMClient(LLMSettings(), EmbeddingSettings())

    await client.chat_structured(
        [{"role": "user", "content": "x"}], schema_name="control", schema={}
    )

    payload = captured[0]
    assert payload["temperature"] == 0
    assert payload["max_tokens"] == LLMSettings().max_output_tokens_control
    assert payload["response_format"]["type"] == "json_schema"


@pytest.mark.asyncio
async def test_structured_budget_override_is_honored(captured):
    client = LLMClient(LLMSettings(), EmbeddingSettings())

    await client.chat_structured(
        [{"role": "user", "content": "x"}],
        schema_name="memory_extraction",
        schema={},
        max_output_tokens=900,
    )

    assert captured[0]["max_tokens"] == 900
    assert captured[0]["temperature"] == 0


@pytest.mark.asyncio
async def test_plain_chat_keeps_server_default_temperature(captured):
    client = LLMClient(LLMSettings(), EmbeddingSettings())

    await client.chat([{"role": "user", "content": "x"}])

    assert "temperature" not in captured[0]
    assert captured[0]["max_tokens"] == LLMSettings().max_output_tokens_chat


def _responder(monkeypatch, choice: dict) -> None:
    async def fake_post(base_url, path, payload, timeout, **kwargs):
        return {"choices": [choice]}

    monkeypatch.setattr(LLMClient, "_post", staticmethod(fake_post))


@pytest.mark.asyncio
async def test_output_cut_off_by_the_token_cap_is_reported_as_truncation(monkeypatch):
    """A grammar-constrained generation that runs out of budget stops mid-token.

    Observed live 2026-07-25: a 37-event weekly summary needed 856 completion
    tokens under a 400-token cap, so the server returned finish_reason "length"
    and an unterminated JSON string. Reporting that as ordinary malformed JSON
    made the retry regenerate the same oversized answer.
    """
    _responder(
        monkeypatch,
        {
            "finish_reason": "length",
            "message": {"content": '{"decision": "finish", "result": "Monday 05:30 Morning Pra'},
        },
    )
    client = LLMClient(LLMSettings(), EmbeddingSettings())

    with pytest.raises(TruncatedOutputError):
        await client.chat_structured(
            [{"role": "user", "content": "x"}], schema_name="agent_decision", schema={}
        )


@pytest.mark.asyncio
async def test_truncation_error_is_a_structured_output_error(monkeypatch):
    """Existing callers that only know StructuredOutputError keep working."""
    _responder(
        monkeypatch,
        {"finish_reason": "length", "message": {"content": '{"decision": "fin'}},
    )
    client = LLMClient(LLMSettings(), EmbeddingSettings())

    with pytest.raises(StructuredOutputError):
        await client.chat_structured(
            [{"role": "user", "content": "x"}], schema_name="agent_decision", schema={}
        )


@pytest.mark.asyncio
async def test_malformed_output_without_length_stays_a_plain_structured_error(monkeypatch):
    _responder(monkeypatch, {"finish_reason": "stop", "message": {"content": "not json at all"}})
    client = LLMClient(LLMSettings(), EmbeddingSettings())

    with pytest.raises(StructuredOutputError) as caught:
        await client.chat_structured(
            [{"role": "user", "content": "x"}], schema_name="agent_decision", schema={}
        )
    assert not isinstance(caught.value, TruncatedOutputError)


@pytest.mark.asyncio
async def test_complete_document_is_accepted_even_at_the_length_boundary(monkeypatch):
    """Only unparseable output is truncation; a whole document is still a decision."""
    _responder(
        monkeypatch,
        {"finish_reason": "length", "message": {"content": '{"decision": "complete_step"}'}},
    )
    client = LLMClient(LLMSettings(), EmbeddingSettings())

    parsed = await client.chat_structured(
        [{"role": "user", "content": "x"}], schema_name="agent_decision", schema={}
    )
    assert parsed == {"decision": "complete_step"}
