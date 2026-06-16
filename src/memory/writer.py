"""Async memory write pipeline with PII redaction and deduplication."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections import deque
from datetime import datetime
from typing import Any

import numpy as np

from src.config import get_config
from .embedding import get_embedding_model
from .store import get_memory_store


class MemoryWriter:
    """Non-blocking memory write queue with dedup and PII scanning."""

    def __init__(self):
        mem_config = get_config().section("memory.write")
        self._queue: deque[dict[str, Any]] = deque(maxlen=mem_config.get("queue_max_depth", 10))
        self._dedup_threshold = mem_config.get("dedup_threshold", 0.92)
        self._store = get_memory_store()
        self._embedder = get_embedding_model()
        self._running = False

    def queue_write(self, content: str, chunk_type: str = "episodic",
                    metadata: dict[str, Any] | None = None):
        entry = {
            "content": content,
            "type": chunk_type,
            "metadata": metadata or {},
            "timestamp": datetime.utcnow().isoformat(),
        }
        self._queue.append(entry)

    async def flush(self):
        while self._queue:
            entry = self._queue.popleft()
            await self._write_entry(entry)

    async def _write_entry(self, entry: dict[str, Any]):
        content = entry["content"]
        redacted = self._redact_pii(content)

        if await self._is_duplicate(redacted):
            return

        chunk_id = f"ep_{uuid.uuid4().hex[:12]}"
        vector = self._embedder.encode_single(redacted)

        metadata = {**entry["metadata"], "created_at": entry["timestamp"]}
        self._store.add_chunk(
            chunk_id=chunk_id,
            chunk_type=entry["type"],
            content=redacted,
            metadata=metadata,
            vector=vector,
            collection=entry["type"],
        )

    def _redact_pii(self, text: str) -> str:
        sec_config = get_config().section("security.pii")
        if not sec_config.get("enabled", True):
            return text
        try:
            from presidio_analyzer import AnalyzerEngine
            from presidio_anonymizer import AnonymizerEngine
            analyzer = AnalyzerEngine()
            analyzer_results = analyzer.analyze(text, language="en")
            if analyzer_results:
                anonymizer = AnonymizerEngine()
                return anonymizer.anonymize(text, analyzer_results)
        except Exception:
            pass
        return text

    async def _is_duplicate(self, content: str) -> bool:
        vector = self._embedder.encode_single(content)
        results = self._store.search_vector(vector)
        for result in results[:3]:
            if result["score"] > self._dedup_threshold:
                return True
        return False


memory_writer: MemoryWriter | None = None


def get_memory_writer() -> MemoryWriter:
    global memory_writer
    if memory_writer is None:
        memory_writer = MemoryWriter()
    return memory_writer
