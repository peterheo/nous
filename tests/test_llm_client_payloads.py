"""LLMClient request payloads: structured calls are deterministic and budgeted."""

from __future__ import annotations

import pytest

from harness.config import EmbeddingSettings, LLMSettings
from harness.llm.client import LLMClient


@pytest.fixture
def captured(monkeypatch):
    calls: list[dict] = []

    async def fake_post(base_url, path, payload, timeout):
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
