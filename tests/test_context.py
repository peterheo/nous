"""Tests for Context Assembly."""

import pytest
from src.reasoning.context import ContextPackage
from src.memory.retriever import MemoryChunk


def test_context_build_basic():
    ctx = ContextPackage(
        session_goal="Test project",
        session_turn=3,
        task_description="Write a Python function",
        tier="simple",
        user_message="Write a function that sorts a list",
        output_cap=500,
    )
    text = ctx.build()
    assert "[SYSTEM]" in text
    assert "[SESSION]" in text
    assert "[CONTEXT PACKAGE]" in text
    assert "[USER MESSAGE]" in text
    assert "500 tokens" in text
    assert "Test project" in text


def test_context_with_memories():
    memories = [
        MemoryChunk(id="m1", content="User prefers Python", score=0.9),
        MemoryChunk(id="m2", content="User works with FastAPI", score=0.8),
    ]
    ctx = ContextPackage(
        memories=memories,
        user_message="Write FastAPI code",
        tier="standard",
        output_cap=800,
    )
    text = ctx.build()
    assert "[1] User prefers Python" in text
    assert "[2] User works with FastAPI" in text


def test_context_no_memories():
    ctx = ContextPackage(
        user_message="Hello",
        tier="simple",
        output_cap=500,
    )
    text = ctx.build()
    assert "No relevant history found" in text


def test_context_trim_budget():
    long_memories = [
        MemoryChunk(id=f"m{i}", content="A" * 1000, score=0.9 - i * 0.05)
        for i in range(20)
    ]
    ctx = ContextPackage(
        memories=long_memories,
        user_message="Test",
        tier="standard",
        output_cap=800,
    )
    trimmed = ctx.trim_to_budget(hard_ceiling=1000)
    assert len(trimmed.memories) < len(long_memories)
    assert trimmed.count_tokens() <= 1000


def test_context_token_count():
    ctx = ContextPackage(
        user_message="Hello world",
        tier="simple",
        output_cap=500,
    )
    tokens = ctx.count_tokens()
    assert tokens > 0
    assert tokens < 500
