"""Tests for Pipeline orchestration."""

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
    assert result.reflection_cycles == 0
    assert result.plan_steps == 0
    assert result.thermal_downgraded is False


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
        reflection_cycles=2,
        plan_steps=3,
        thermal_downgraded=True,
    )
    assert result.tier == "complex"
    assert result.memories_injected == 5
    assert result.transparency_note == "May be incomplete"
    assert result.reflection_cycles == 2
    assert result.plan_steps == 3
    assert result.thermal_downgraded is True


def test_pipeline_result_reflection_only():
    result = PipelineResult(
        response="Revised response",
        session_id="test_003",
        tier="standard",
        latency_ms=20000,
        tokens_used=600,
        reflection_cycles=1,
    )
    assert result.reflection_cycles == 1
    assert result.plan_steps == 0
    assert result.thermal_downgraded is False


def test_pipeline_result_planning_only():
    result = PipelineResult(
        response="Planned response",
        session_id="test_004",
        tier="complex",
        latency_ms=35000,
        tokens_used=900,
        plan_steps=4,
    )
    assert result.plan_steps == 4
    assert result.reflection_cycles == 0
