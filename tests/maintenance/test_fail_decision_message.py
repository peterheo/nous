"""Regression: a `fail` decision missing its message must not burn strikes.

Recorded as a known trap on 2026-07-25 and still live in task_380154df, where it
fired twice. The model chose ``decision: "fail"`` without a ``message``; the
schema rejected it, and each retry cost a consecutive-failure strike, so a task
asking to fail gracefully died as "budget exhausted" instead.

``message`` is explanatory only on this branch — ``graph.dispatch_decision``
copies it into ``fail_reason`` and the task fails either way — so it defaults.
``ask_user`` keeps raising: an empty question has no sensible default.
"""

from __future__ import annotations

import pytest

from harness.agent.schema import SchemaValueError, validate_decision_document

DEFAULT = "the model reported failure without a stated reason"


def test_fail_without_message_defaults_instead_of_raising():
    result = validate_decision_document({"decision": "fail"})
    assert result["decision"] == "fail"
    assert result["message"] == DEFAULT


@pytest.mark.parametrize("message", ["", "   ", None, 42, {"a": 1}])
def test_fail_with_unusable_message_defaults(message):
    result = validate_decision_document({"decision": "fail", "message": message})
    assert result["message"] == DEFAULT


def test_fail_preserves_a_real_message():
    result = validate_decision_document(
        {"decision": "fail", "message": "  the forecast source returned stale data  "}
    )
    assert result["message"] == "the forecast source returned stale data"


def test_ask_user_without_message_still_raises():
    with pytest.raises(SchemaValueError, match="ask_user_message"):
        validate_decision_document({"decision": "ask_user"})
