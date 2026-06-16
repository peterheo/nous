"""Tests for Executive Controller classification parsing."""

import pytest
from src.executive.controller import ClassificationResult, ExecutiveController


def test_classification_defaults():
    result = ClassificationResult()
    assert result.tier == "standard"
    assert result.task_type == "other"
    assert result.required_skill_domains == []
    assert result.memory_query == ""
    assert result.goal_update is None


def test_classification_full():
    result = ClassificationResult(
        tier="complex",
        task_type="architecture_design",
        required_skill_domains=["kubernetes", "networking"],
        memory_query="K8s migration patterns",
        tool_hints=["web_search"],
        goal_update="Design K8s migration",
        reasoning="Multi-step planning required",
    )
    assert result.tier == "complex"
    assert len(result.required_skill_domains) == 2
    assert result.tool_hints == ["web_search"]


def test_parse_valid_json():
    ctrl = ExecutiveController.__new__(ExecutiveController)

    text = '{"tier": "simple", "task_type": "explanation", "required_skill_domains": [], "memory_query": "test", "tool_hints": [], "goal_update": null, "reasoning": "factual query"}'
    result = ctrl._parse_result(text)
    assert result.tier == "simple"
    assert result.task_type == "explanation"


def test_parse_json_with_extra_text():
    ctrl = ExecutiveController.__new__(ExecutiveController)

    text = 'Here is the classification: {"tier": "standard", "task_type": "debugging", "required_skill_domains": ["python"], "memory_query": "debug patterns", "tool_hints": [], "goal_update": null, "reasoning": "debug task"}'
    result = ctrl._parse_result(text)
    assert result.tier == "standard"


def test_parse_malformed_fallback():
    ctrl = ExecutiveController.__new__(ExecutiveController)

    result = ctrl._parse_result("this is not json at all")
    assert result.tier == "standard"
    assert result.task_type == "other"
