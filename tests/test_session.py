"""Tests for Session State Manager."""

import pytest
from src.session.models import SessionState, TurnHistory
from src.session.manager import SessionManager


def test_session_creation():
    state = SessionState(session_id="test_001", active_goal="Test goal")
    assert state.session_id == "test_001"
    assert state.active_goal == "Test goal"
    assert state.turn_count == 0
    assert len(state.turn_history) == 0


def test_session_add_turn():
    state = SessionState(session_id="test_002")
    state.add_turn("First query", "simple", tokens_used=100)
    assert state.turn_count == 1
    assert len(state.turn_history) == 1
    assert state.turn_history[0].summary == "First query"
    assert state.turn_history[0].tier == "simple"
    assert state.context_window_boundary == 100


def test_session_json_roundtrip():
    state = SessionState(session_id="test_003", active_goal="Round trip")
    state.add_turn("Query 1", "standard", tokens_used=200)
    data = state.to_json()
    restored = SessionState.from_json(data)
    assert restored.session_id == state.session_id
    assert restored.active_goal == state.active_goal
    assert restored.turn_count == state.turn_count


def test_session_manager_create_and_get():
    manager = SessionManager()
    state = manager.create_session("Test goal")
    assert state is not None
    assert state.session_id.startswith("sess_")

    loaded = manager.get_session(state.session_id)
    assert loaded is not None
    assert loaded.active_goal == "Test goal"


def test_session_manager_update_goal():
    manager = SessionManager()
    state = manager.create_session("Original goal")
    updated = manager.update_goal(state.session_id, "New goal")
    assert updated is not None
    assert updated.active_goal == "New goal"


def test_session_manager_nonexistent():
    manager = SessionManager()
    result = manager.get_session("nonexistent_id")
    assert result is None
