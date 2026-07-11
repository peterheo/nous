"""Pytest configuration and fixtures."""

import pytest

from src.executive.controller import ClassificationResult
from src.session.models import SessionState


@pytest.fixture
def sample_session():
    return SessionState(
        session_id="test_sess_001",
        active_goal="Testing the cognitive harness",
        turn_count=0,
    )


@pytest.fixture
def sample_classification():
    return ClassificationResult(
        tier="standard",
        task_type="code_generation",
        required_skill_domains=["python"],
        memory_query="python async patterns",
        tool_hints=[],
        goal_update=None,
        reasoning="User wants code generation",
    )
