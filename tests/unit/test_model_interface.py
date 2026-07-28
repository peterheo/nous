"""The model boundary (invariant 9).

Nothing here tests whether the model is smart — only the contract the
harness holds it to, asserted on the wire payload rather than inferred.
"""

from __future__ import annotations

import json

import httpx
import pytest

from harness.config import EmbeddingSettings, LLMSettings
from harness.llm.client import LLMClient, StructuredOutputError, TruncatedOutputError
from harness.llm.fake import FakeLLM

SCHEMA = {
    "type": "object",
    "properties": {"decision": {"type": "string"}, "arguments": {"type": "object"}},
    "required": ["decision", "arguments"],
    "additionalProperties": False,
}
FINISH = '{"decision": "finish", "arguments": {}}'


class RecordingTransport(httpx.AsyncBaseTransport):
    """A fake endpoint. The network is not ours; the client is, so it runs."""

    def __init__(self, content, *, finish_reason="stop"):
        self.content = content
        self.finish_reason = finish_reason
        self.requests: list[dict] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": self.content}, "finish_reason": self.finish_reason}
                ]
            },
        )


def client_with(transport):
    client = LLMClient(llm=LLMSettings(), embeddings=EmbeddingSettings())
    base_url = LLMSettings().base_url
    client._clients = {  # noqa: SLF001 - injecting the faked network boundary
        base_url: httpx.AsyncClient(transport=transport, base_url=base_url)
    }
    return client


async def structured(client, **kwargs):
    return await client.chat_structured(
        [{"role": "user", "content": "decide"}], schema_name="decision", schema=SCHEMA, **kwargs
    )


async def test_a_structured_call_constrains_the_grammar_and_decodes_greedily():
    """Structured output comes from a strict schema, not from asking nicely.
    A stochastic decision path once made the same fact-bearing turn store a
    fact on one run and nothing on the next (observed live 2026-07-12)."""
    transport = RecordingTransport(FINISH)

    result = await structured(client_with(transport), max_output_tokens=1234)

    (payload,) = transport.requests
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["schema"] == SCHEMA
    assert payload["response_format"]["json_schema"]["strict"] is True
    assert payload["temperature"] == 0
    assert payload["max_tokens"] == 1234
    assert result == {"decision": "finish", "arguments": {}}


@pytest.mark.parametrize(
    "content",
    [
        "not json at all",
        'Sure! Here is your JSON: {"decision": "finish"}',
        "{unclosed: ",
        "",
        "[1, 2, 3]",
        '"a string"',
    ],
)
async def test_a_non_object_document_is_rejected_not_salvaged(content):
    """There is no "find the JSON in the prose" path, by design. Adding one
    would make the grammar constraint optional in practice."""
    with pytest.raises(StructuredOutputError):
        await structured(client_with(RecordingTransport(content)))


async def test_truncation_is_distinguishable_from_malformation():
    """The remedies differ — raise the budget, or fix the schema. One opaque
    error made a real finish decision look like a model bug when it was a
    400-token cap on an 856-token answer. A document that *parsed* at the
    limit is whole: the grammar closed it."""
    cut_off = RecordingTransport('{"decision": "finish", "argum', finish_reason="length")
    complete = RecordingTransport(FINISH, finish_reason="length")

    with pytest.raises(TruncatedOutputError, match="cut off by the output token limit"):
        await structured(client_with(cut_off))

    assert await structured(client_with(complete)) == {"decision": "finish", "arguments": {}}
    assert issubclass(TruncatedOutputError, StructuredOutputError)


async def test_the_fake_model_can_force_every_branch_the_loop_must_survive():
    """Scripted sequence, a scripted failure that does not poison later
    calls, loud exhaustion on an unexpected extra call, and a deterministic
    embedder."""
    fake = FakeLLM(dimension=8)
    fake.add_structured_sequence(
        "decision",
        [
            {"decision": "call_tool", "arguments": {"tool_id": "web_search"}},
            StructuredOutputError("malformed"),
            {"decision": "finish", "arguments": {}},
        ],
    )
    ask = lambda: fake.chat_structured(  # noqa: E731
        [{"role": "user", "content": "go"}], schema_name="decision", schema=SCHEMA
    )

    assert (await ask())["decision"] == "call_tool"
    with pytest.raises(StructuredOutputError):
        await ask()
    assert (await ask())["decision"] == "finish"
    with pytest.raises(AssertionError, match="exhausted"):
        await ask()

    with pytest.raises(AssertionError, match="no canned structured response"):
        await fake.chat_structured(
            [{"role": "user", "content": "go"}], schema_name="unexpected", schema=SCHEMA
        )

    assert await fake.embed("same text") == await fake.embed("same text")
    assert len(await fake.embed("x")) == 8
