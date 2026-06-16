"""Tests for Memory Retrieval components."""

import pytest
from src.memory.retriever import MemoryChunk


def test_memory_chunk_creation():
    chunk = MemoryChunk(
        id="test_001",
        content="Test memory content",
        score=0.85,
        type="episodic",
    )
    assert chunk.id == "test_001"
    assert chunk.score == 0.85
    assert chunk.metadata == {}


def test_memory_chunk_with_metadata():
    chunk = MemoryChunk(
        id="test_002",
        content="Another memory",
        score=0.72,
        metadata={"created_at": "2026-01-01", "tags": ["test"]},
    )
    assert chunk.metadata["tags"] == ["test"]
