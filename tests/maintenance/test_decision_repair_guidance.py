"""Regression: a rejected decision must be told what to do differently.

Every task death in the 2026-07-24..27 series was a recovery failure, not a
detection failure — the schema caught the fault correctly each time, and the
task died because the message back to the model was a bare identifier. Told
"your decision was rejected: all_steps_complete_requires_finish_or_revise", a
model has no way to learn which decisions remain legal, so it resends the same
shape until the strikes run out (task_380154df, one decision from success).

The identifier stays the stable value recorded in `invalid_decision_output`;
only the prose reaches the model.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from harness.agent import graph
from harness.agent.schema import (
    _DECISION_REPAIR,
    SchemaValueError,
    decision_repair_guidance,
    validate_decision_document,
)
from harness.config import AgentSettings
from harness.store import db, events, tasks

# Every identifier `decide` can end an attempt on: the three it raises itself,
# the two it maps from client errors, its starting value, and everything
# `validate_decision_document` raises.
REACHABLE = {
    "decision_schema_mismatch",
    "invalid_json",
    "output_truncated",
    "decision_shape",
    "decision_value",
    "call_tool_fields",
    "ask_user_message",
    "finish_result",
    "finish_result_meta_summary",
    "step_id",
    "all_steps_complete_requires_finish",
    "all_steps_complete_requires_finish_or_revise",
    "active_step_satisfied_requires_complete_step",
}


def test_every_reachable_rejection_has_guidance():
    assert REACHABLE <= set(_DECISION_REPAIR)


def test_no_guidance_entry_is_unreachable():
    """A stale entry is a silent no-op, so the mapping must not drift past the code."""
    assert set(_DECISION_REPAIR) <= REACHABLE


@pytest.mark.parametrize("reason", sorted(REACHABLE))
def test_guidance_is_prose_rather_than_the_identifier(reason):
    text = decision_repair_guidance(reason)
    # Naming the offending field is fine; handing over the bare identifier,
    # which is what the model used to receive, is the defect.
    assert text != reason
    assert len(text.split()) >= 12, text
    assert not re.fullmatch(r"[a-z_]+", text), text


def test_unknown_reason_falls_back_rather_than_raising():
    assert decision_repair_guidance("something_new") == _DECISION_REPAIR["decision_schema_mismatch"]


def test_the_all_steps_complete_rejection_names_finish_and_revise_plan():
    """The rejection that killed task_380154df, which never said what was legal."""
    text = decision_repair_guidance("all_steps_complete_requires_finish_or_revise")
    assert "finish" in text
    assert "revise_plan" in text
    # A model that wants to give up here must know a partial answer is a finish,
    # since `fail` is not reachable once every step is complete.
    assert "partial" in text


def test_the_raised_identifiers_all_resolve():
    """Guard the join between the raise sites and the mapping keys."""
    for document, expected in (
        ({"decision": "nope"}, "decision_value"),
        ({"decision": "call_tool"}, "call_tool_fields"),
        ({"decision": "ask_user"}, "ask_user_message"),
        ({"decision": "finish", "result": "  "}, "finish_result"),
        (
            {"decision": "finish", "result": "I've completed the task."},
            "finish_result_meta_summary",
        ),
        ({"decision": "complete_step", "step_id": 3}, "step_id"),
    ):
        with pytest.raises(SchemaValueError) as caught:
            validate_decision_document(document)
        reason = str(caught.value)
        assert reason == expected
        assert decision_repair_guidance(reason) is not _DECISION_REPAIR["decision_schema_mismatch"]


@pytest.mark.asyncio
async def test_the_recorded_event_keeps_the_code_and_carries_the_guidance(tmp_path):
    """Diagnosis greps the code; it also needs what the model was actually told."""
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    task = tasks.create(
        database,
        goal="check the recorded strike payload",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_guidance",
        enqueue=False,
    )
    reason = "all_steps_complete_requires_finish_or_revise"
    deps = SimpleNamespace(database=database)
    await graph.record_decision_failure(
        {"task_id": task.task_id, "trace_id": "trace_guidance", "invalid_reason": reason},
        {"configurable": {"deps": deps}},
    )
    recorded = [
        event for event in events.list_events(database) if event.type == "invalid_decision_output"
    ]
    assert len(recorded) == 1
    assert recorded[0].payload["reason"] == reason
    assert recorded[0].payload["guidance"] == decision_repair_guidance(reason)
