"""Tests for Pipeline orchestration."""

import pytest
from src.pipeline import PipelineResult


def test_pipeline_result_defaults():
    result = PipelineResult(
        response="Test response",
        session_id="test_001",
        tier="simple",
        latency_ms=5000,
        tokens_used=200,
    )
    assert result.response == "Test response"
    assert result.memories_injected == 0
    assert result.transparency_note == ""
    assert result.trace_id == ""


def test_pipeline_result_full():
    result = PipelineResult(
        response="Full response",
        session_id="test_002",
        tier="complex",
        latency_ms=45000,
        tokens_used=950,
        memories_injected=5,
        transparency_note="May be incomplete",
        trace_id="tr_abc123",
    )
    assert result.tier == "complex"
    assert result.memories_injected == 5
    assert result.transparency_note == "May be incomplete"
