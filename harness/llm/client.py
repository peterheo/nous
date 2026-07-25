"""HTTP client for the llama.cpp OpenAI-compatible generation and embedding servers."""

from __future__ import annotations

import json
from typing import Any, Protocol

import httpx

from harness.config import EmbeddingSettings, LLMSettings

Message = dict[str, str]


class StructuredOutputError(RuntimeError):
    """The model did not produce output conforming to the requested schema."""


class TruncatedOutputError(StructuredOutputError):
    """Generation ran out of output budget, so the JSON document is incomplete.

    Distinct from malformed output because the remedy is different: the model
    obeyed the schema and simply had more to say than the cap allowed, so the
    useful instruction is "be shorter", not "return valid JSON".
    """


class LLMProvider(Protocol):
    async def chat(self, messages: list[Message]) -> str: ...

    async def chat_structured(
        self,
        messages: list[Message],
        *,
        schema_name: str,
        schema: dict[str, Any],
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]: ...

    async def embed(self, text: str) -> list[float]: ...


class LLMClient:
    """Structured output is requested only via ``response_format json_schema``."""

    def __init__(self, llm: LLMSettings, embeddings: EmbeddingSettings) -> None:
        self._llm = llm
        self._embeddings = embeddings

    async def chat(self, messages: list[Message]) -> str:
        payload = {
            "model": self._llm.model,
            "messages": messages,
            "max_tokens": self._llm.max_output_tokens_chat,
        }
        data = await self._post(
            self._llm.base_url, "/v1/chat/completions", payload, self._llm.timeout_s
        )
        return data["choices"][0]["message"]["content"]

    async def chat_structured(
        self,
        messages: list[Message],
        *,
        schema_name: str,
        schema: dict[str, Any],
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        payload = {
            "model": self._llm.model,
            "messages": messages,
            # Structured calls are decisions, not prose: greedy decoding so
            # the same turn always yields the same candidates. Left unset,
            # the server default (~0.8) made extraction stochastic — the
            # same fact-bearing turn stored facts on one run and nothing on
            # the next (observed live 2026-07-12). Plain chat keeps the
            # server default; conversation may be creative, judgment not.
            "temperature": 0,
            # The control default is sized for one small decision object;
            # list-producing schemas (extraction) pass their own budget so
            # truncation cannot corrupt the constrained JSON mid-document.
            "max_tokens": max_output_tokens or self._llm.max_output_tokens_control,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            },
        }
        data = await self._post(
            self._llm.base_url, "/v1/chat/completions", payload, self._llm.timeout_s
        )
        choice = data["choices"][0]
        content = choice["message"]["content"]
        # The grammar constraint makes the message content the JSON document
        # itself; this is not extraction of JSON embedded in free text.
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as error:
            # A grammar-constrained generation that exhausts max_tokens simply
            # stops emitting, leaving the document unterminated. Only an
            # unparseable document counts as truncation: if it parsed, the
            # grammar closed it and the decision is whole.
            if choice.get("finish_reason") == "length":
                raise TruncatedOutputError(
                    f"structured output for schema {schema_name!r} was cut off by the "
                    "output token limit"
                ) from error
            raise StructuredOutputError(
                f"non-JSON structured output for schema {schema_name!r}"
            ) from error
        if not isinstance(parsed, dict):
            raise StructuredOutputError(
                f"structured output for schema {schema_name!r} is not a JSON object"
            )
        return parsed

    async def embed(self, text: str) -> list[float]:
        data = await self._post(
            self._embeddings.base_url,
            "/v1/embeddings",
            {"input": text},
            self._embeddings.timeout_s,
        )
        return data["data"][0]["embedding"]

    @staticmethod
    async def _post(
        base_url: str, path: str, payload: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=base_url, timeout=timeout) as client:
            response = await client.post(path, json=payload)
            response.raise_for_status()
            return response.json()
