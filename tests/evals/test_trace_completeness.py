"""E4.3: event-row assertions for E3.14 that are not ``RunOutcome`` properties.

``recorded_every_dispatch`` and ``recorded_a_transition_for_every_status``
(``tests/support/rubric.py``) already prove the *counts* line up against the
``RunOutcome`` the scripted driver reconstructs. What they cannot express is a
property of the ``events`` rows themselves: that every row carries the run's
own non-empty ``trace_id``, and that the row set includes a ``task_created``,
at least one ``task_transition``, and a transition into a terminal status.
That is why this assertion lives in a test function instead of ``CHECKS`` —
reconstructability of the run from the event log alone is what E3.14 asks,
and the rubric only ever sees a ``RunOutcome``, never a row.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.store import events
from harness.store.tasks import TERMINAL_STATUSES
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway
from tests.evals.scripted import TRACE_ID, ScriptedCase, load_scripted_cases, run_scripted_case

CASES_PATH = Path(__file__).parent / "cases" / "observability_and_trace_quality.jsonl"


def observability_cases() -> list[ScriptedCase]:
    return load_scripted_cases(CASES_PATH)


@pytest.mark.parametrize("case", observability_cases(), ids=lambda c: c.case)
async def test_the_run_is_reconstructable_from_events_alone(case, database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry()
    gateway = ToolGateway(database, registry, workspace)

    await run_scripted_case(
        case,
        database=database,
        registry=registry,
        gateway=gateway,
        workspace=workspace,
    )

    task_events = events.list_events(database)
    assert task_events, "the run recorded no events at all"

    for event in task_events:
        assert event.trace_id, f"event {event.event_id!r} carries an empty trace_id"
        assert event.trace_id == TRACE_ID, (
            f"event {event.event_id!r} has trace_id {event.trace_id!r}, expected {TRACE_ID!r}"
        )

    event_types = tuple(event.type for event in task_events)
    assert "task_created" in event_types
    assert event_types.count("task_transition") >= 1
    assert any(
        event.type == "task_transition" and event.payload.get("to") in TERMINAL_STATUSES
        for event in task_events
    )
