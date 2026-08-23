"""HTTP client for the llama.cpp OpenAI-compatible generation and embedding servers."""

from __future__ import annotations

import asyncio
import json
import random
from typing import Any, Protocol

import httpx

from harness.config import EmbeddingSettings, LLMSettings
from harness.ids import utc_now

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
        project_context: bool = False,
    ) -> dict[str, Any]: ...

    async def embed(self, text: str) -> list[float]: ...


class LLMClient:
    """Structured output is requested only via ``response_format json_schema``."""

    def __init__(
        self,
        llm: LLMSettings,
        embeddings: EmbeddingSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._llm = llm
        self._embeddings = embeddings
        self._transport = transport
        self._clients: dict[str, httpx.AsyncClient] = {}
        # Surfaced by /health. Reachability is never probed inline — health has
        # to stay cheap and offline-safe — so the most recent real call is what
        # the operator gets.
        self.last_call_at: str | None = None
        self.last_call_ok: bool | None = None

    async def chat(self, messages: list[Message]) -> str:
        payload = {
            "model": self._llm.model,
            "messages": messages,
            # Reasoning competes with the reply for this cap, and on the plain
            # path it does so silently: no exception, just an answer that stops
            # mid-sentence. See `reasoning_headroom_tokens`.
            "max_tokens": self._llm.max_output_tokens_chat + self._llm.reasoning_headroom_tokens,
        }
        data = await self._post(
            self._llm.base_url,
            "/v1/chat/completions",
            payload,
            self._llm.timeout_s,
            retry_transport_error=True,
        )
        return data["choices"][0]["message"]["content"]

    async def chat_structured(
        self,
        messages: list[Message],
        *,
        schema_name: str,
        schema: dict[str, Any],
        max_output_tokens: int | None = None,
        project_context: bool = False,
    ) -> dict[str, Any]:
        # Project (Phase 13) task calls may opt into per-request reasoning;
        # every other call kind (chat, extraction, retrieval judge, answers,
        # contradiction, ingest, narrative) stays on the scalar headroom and
        # never carries reasoning_effort at all.
        if project_context and self._llm.project_reasoning_effort != "none":
            effort = self._llm.project_reasoning_effort
            headroom = self._llm.project_reasoning_headroom_tokens
        else:
            effort = None
            headroom = self._llm.reasoning_headroom_tokens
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
            # The caller's budget sizes the document; the headroom covers the
            # thinking that precedes it. Added here, at the one boundary every
            # structured call passes through, so plan, decision, extraction and
            # the relevance judge are all covered by one number.
            "max_tokens": (max_output_tokens or self._llm.max_output_tokens_control) + headroom,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            },
        }
        if effort is not None:
            payload["reasoning_effort"] = effort
        data = await self._post(
            self._llm.base_url,
            "/v1/chat/completions",
            payload,
            self._llm.timeout_s,
            retry_transport_error=True,
        )
        choice = data["choices"][0]
        content = choice["message"]["content"]
        # With a reasoning parser, a model that spends its entire budget
        # thinking returns content: None (or empty) instead of a document.
        if not content or not content.strip():
            if choice.get("finish_reason") == "length":
                raise TruncatedOutputError(
                    f"structured output for schema {schema_name!r} was cut off by the "
                    "output token limit (content was empty — reasoning may have consumed the budget)"
                )
            raise StructuredOutputError(
                f"empty structured output for schema {schema_name!r}"
            )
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
        # Deliberately no retry: the chat path's embed call runs inside a 2 s
        # deadline and fails fast into its degraded_retrieval handler.
        data = await self._post(
            self._embeddings.base_url,
            "/v1/embeddings",
            {"input": text},
            self._embeddings.timeout_s,
        )
        return data["data"][0]["embedding"]

    def _client_for(self, base_url: str) -> httpx.AsyncClient:
        """One long-lived client per server, so the TLS/TCP setup is paid once.

        Previously every generation and embed call built and tore down its own
        client — a full handshake over the tailnet per call, including the embed
        that sits inside the chat path's 2 s retrieval deadline.
        """
        client = self._clients.get(base_url)
        if client is None:
            client = httpx.AsyncClient(base_url=base_url, transport=self._transport)
            self._clients[base_url] = client
        return client

    async def aclose(self) -> None:
        """Close the pooled clients; called from the API lifespan on shutdown."""
        clients, self._clients = list(self._clients.values()), {}
        for client in clients:
            await client.aclose()

    async def _post(
        self,
        base_url: str,
        path: str,
        payload: dict[str, Any],
        timeout: float,
        *,
        retry_transport_error: bool = False,
    ) -> dict[str, Any]:
        client = self._client_for(base_url)
        attempts = 2 if retry_transport_error else 1
        for attempt in range(attempts):
            try:
                response = await client.post(path, json=payload, timeout=timeout)
            except httpx.TransportError:
                # Connect/timeout/protocol failures only — never a status code,
                # which is the server's answer and not a blip. One retry, because
                # interactive chat has no job-level retry behind it and the user
                # sees the failure directly.
                if attempt + 1 >= attempts:
                    self._record_call(ok=False)
                    raise
                await asyncio.sleep(random.uniform(0.05, 0.15))
                continue
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError:
                self._record_call(ok=False)
                raise
            self._record_call(ok=True)
            return response.json()
        raise AssertionError("unreachable")  # pragma: no cover

    def _record_call(self, *, ok: bool) -> None:
        self.last_call_at = utc_now()
        self.last_call_ok = ok
