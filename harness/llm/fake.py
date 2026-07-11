"""Deterministic in-memory fake of the LLM client interface for offline tests."""

from __future__ import annotations

import hashlib
from typing import Any

from harness.llm.client import Message, StructuredOutputError


class FakeLLM:
    """Canned responses match on schema name or a substring of the last message."""

    def __init__(self, dimension: int = 768) -> None:
        self.dimension = dimension
        self._chat_responses: list[tuple[str, str]] = []
        self._structured_responses: dict[str, dict[str, Any]] = {}
        self._structured_failures: set[str] = set()
        self.chat_calls: list[list[Message]] = []
        self.structured_calls: list[tuple[str, list[Message]]] = []
        self.embed_calls: list[str] = []

    def add_chat(self, last_message_substring: str, response: str) -> None:
        self._chat_responses.append((last_message_substring, response))

    def add_structured(self, schema_name: str, response: dict[str, Any]) -> None:
        self._structured_responses[schema_name] = response

    def fail_structured(self, schema_name: str) -> None:
        self._structured_failures.add(schema_name)

    async def chat(self, messages: list[Message]) -> str:
        self.chat_calls.append([dict(message) for message in messages])
        last = messages[-1]["content"]
        for substring, response in self._chat_responses:
            if substring in last:
                return response
        raise AssertionError(f"no canned chat response matches last message: {last!r}")

    async def chat_structured(
        self, messages: list[Message], *, schema_name: str, schema: dict[str, Any]
    ) -> dict[str, Any]:
        self.structured_calls.append((schema_name, [dict(m) for m in messages]))
        if schema_name in self._structured_failures:
            raise StructuredOutputError(f"canned failure for schema {schema_name!r}")
        if schema_name in self._structured_responses:
            return self._structured_responses[schema_name]
        raise AssertionError(f"no canned structured response for schema {schema_name!r}")

    async def embed(self, text: str) -> list[float]:
        self.embed_calls.append(text)
        vector: list[float] = []
        counter = 0
        while len(vector) < self.dimension:
            digest = hashlib.sha256(f"{counter}:{text}".encode()).digest()
            vector.extend(byte / 127.5 - 1.0 for byte in digest)
            counter += 1
        return vector[: self.dimension]
