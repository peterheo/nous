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
from harness.llm.schemas import structured_schemas, unsupported_keywords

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


def client_with(transport, llm: LLMSettings | None = None):
    llm = llm or LLMSettings()
    client = LLMClient(llm=llm, embeddings=EmbeddingSettings())
    base_url = llm.base_url
    client._clients = {  # noqa: SLF001 - injecting the faked network boundary
        base_url: httpx.AsyncClient(transport=transport, base_url=base_url)
    }
    return client


async def structured(client, *, project_context: bool = False, **kwargs):
    return await client.chat_structured(
        [{"role": "user", "content": "decide"}],
        schema_name="decision",
        schema=SCHEMA,
        project_context=project_context,
        **kwargs,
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


async def test_reasoning_headroom_is_added_to_a_budget_never_taken_out_of_it():
    """A thinking model spends the same `max_tokens` on reasoning it spends on
    the answer, so a cap sized for content alone is gone before the content
    starts. On 2026-08-10 the 900-token plan cap went entirely to reasoning and
    came back with empty content.

    The room for thinking therefore arrives *on top of* each content budget and
    never by reinterpreting one — `max_output_tokens_plan` is also the
    P4_TOKEN_BUDGET limit on how long a plan may be, so a budget that quietly
    meant "content plus thinking" would license longer plans as a side effect.
    At zero the wire payload must be byte-identical to a non-thinking
    deployment's, which is what keeps this switchable per deployment.
    """
    thinking = LLMSettings(reasoning_headroom_tokens=4096)

    structured_transport = RecordingTransport(FINISH)
    await structured(client_with(structured_transport, thinking), max_output_tokens=900)
    assert structured_transport.requests[0]["max_tokens"] == 900 + 4096

    control_transport = RecordingTransport(FINISH)
    await structured(client_with(control_transport, thinking))
    assert control_transport.requests[0]["max_tokens"] == (
        LLMSettings().max_output_tokens_control + 4096
    )

    # The plain path truncates silently — no exception, just an answer that
    # stops mid-sentence — so it needs the same room.
    chat_transport = RecordingTransport("hello")
    await client_with(chat_transport, thinking).chat([{"role": "user", "content": "hi"}])
    assert chat_transport.requests[0]["max_tokens"] == LLMSettings().max_output_tokens_chat + 4096

    default_transport = RecordingTransport(FINISH)
    await structured(client_with(default_transport), max_output_tokens=900)
    assert default_transport.requests[0]["max_tokens"] == 900, (
        "with no headroom configured the request must be unchanged from a non-thinking deployment's"
    )


async def test_project_context_false_emits_no_reasoning_effort():
    """Non-project calls never carry reasoning_effort, even when the config
    enables project reasoning — the measured rejection of thinking on plan
    and extraction calls must not be overridden by a flag."""
    settings = LLMSettings(
        project_reasoning_effort="medium",
        project_reasoning_headroom_tokens=4096,
    )
    transport = RecordingTransport(FINISH)
    await structured(client_with(transport, settings), project_context=False)
    assert "reasoning_effort" not in transport.requests[0]
    assert transport.requests[0]["max_tokens"] == LLMSettings().max_output_tokens_control


async def test_project_context_true_with_effort_none_emits_no_reasoning_effort():
    """project_context alone changes nothing — effort must be non-none."""
    settings = LLMSettings(project_reasoning_effort="none")
    transport = RecordingTransport(FINISH)
    await structured(client_with(transport, settings), project_context=True)
    assert "reasoning_effort" not in transport.requests[0]


async def test_project_context_true_with_effort_medium():
    """The project path sends reasoning_effort and uses the project headroom."""
    settings = LLMSettings(
        project_reasoning_effort="medium",
        project_reasoning_headroom_tokens=4096,
    )
    transport = RecordingTransport(FINISH)
    await structured(client_with(transport, settings), max_output_tokens=900, project_context=True)
    req = transport.requests[0]
    assert req["reasoning_effort"] == "medium"
    assert req["max_tokens"] == 900 + 4096


async def test_empty_content_raises_truncated_on_length():
    """With a reasoning parser, a model that spends its entire budget thinking
    returns content: None. This must route to TruncatedOutputError, not crash
    with TypeError on json.loads(None)."""
    transport = RecordingTransport(None, finish_reason="length")
    with pytest.raises(TruncatedOutputError, match="content was empty"):
        await structured(client_with(transport))


async def test_empty_content_raises_structured_error_on_stop():
    """Empty content with finish_reason=stop is a schema error, not truncation."""
    transport = RecordingTransport("", finish_reason="stop")
    with pytest.raises(StructuredOutputError, match="empty structured output"):
        await structured(client_with(transport))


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


def test_no_structured_schema_carries_a_keyword_the_engine_rejects():
    """The fake model never sees a schema, so nothing else offline can catch a
    keyword the serving engine refuses. `uniqueItems` on the relevance judge
    was accepted by llama.cpp and answered with an empty HTTP 500 by vLLM,
    and because the judge fails open every retrieval ran unjudged for a day
    after the swap (DECISIONS.md 2026-08-17).

    The allowlist is evidence from the live sweep, not a reading of the JSON
    Schema spec — so a new keyword fails here until someone posts it to a real
    engine and adds it in `tests/live/test_commissioning.py`'s company.
    """
    offenders = {
        name: sorted(unsupported_keywords(schema))
        for name, schema in structured_schemas().items()
        if unsupported_keywords(schema)
    }

    assert offenders == {}, (
        f"unvetted schema keywords: {offenders}. Post the schema to the configured engine "
        "before widening harness.llm.schemas.SUPPORTED_KEYWORDS."
    )


def test_the_keyword_walk_reaches_a_nested_offender_and_spares_field_names():
    """Both halves matter: the keyword that broke the judge sat two levels
    down beside a legitimate `items`, and a memory field legitimately *named*
    like a keyword is data, not grammar."""
    nested = {
        "type": "object",
        "properties": {"ids": {"type": "array", "items": {"type": "string"}, "uniqueItems": True}},
    }
    field_named_like_a_keyword = {
        "type": "object",
        "properties": {"uniqueItems": {"type": "string", "enum": ["oneOf", "uniqueItems"]}},
    }

    assert unsupported_keywords(nested) == {"uniqueItems"}
    assert unsupported_keywords(field_named_like_a_keyword) == set()
