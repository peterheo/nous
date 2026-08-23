"""Bounded termination (invariant 4).

Driven by scripted fake-model decisions against a real store, real registry,
and real gateway. What is asserted is the machine's shape — the task's
terminal state and the recorded reason — not the model's wording.

Every budget must terminate the task in a legal state with a recorded
reason. A loop that runs forever is the failure this file exists to prevent.

Split out of `test_agent_flow.py` on 2026-08-23 (§T2): this file owns the
repetition and budget-exhaustion paths — verbatim repeats, reworded repeats,
each individual budget, the deadline boundary, and cancellation.
"""

from __future__ import annotations

import pytest

from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings
from harness.llm.fake import FakeLLM
from harness.store import events, tasks
from tests.support.agent_flow import READ_PLAN, TRACE, drive, new_task, scripted


async def test_repeating_the_same_action_does_not_loop_forever(runtime):
    """The same call with the same arguments, over and over, is the classic
    non-terminating agent. It must be caught and stopped."""
    database, _, _ = runtime
    read = {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}}
    fake = scripted(repeat=read)
    task = new_task(database, budgets={**AgentSettings().budget_snapshot(), "max_steps": 6})

    final = await drive(runtime, fake, task.task_id, iterations=12)

    assert final.status in tasks.TERMINAL_STATUSES | {"waiting_for_user"}
    assert final.result


async def test_a_step_may_not_re_decide_one_tool_without_end(runtime):
    """Rephrasing is a loop the fingerprint rule cannot see.

    `(tool_id, arguments_hash)` catches a call repeated verbatim. It is blind
    to the same intent reworded, which is the shape that actually happened:
    nine `web_search` decisions on one step for one goal, and eight on another,
    both varying the query every time. Nine of the ten step-tool pairs with
    three or more calls varied their arguments (live, 2026-07-25..08-08); the
    two worst ended in a failed task and a 100-second one.

    Counted as dispatch *decisions*, so a wide legitimate fan-out is untouched
    — that is the sibling test below.
    """
    database, _, gateway = runtime
    # Distinct files, so every read succeeds with a different receipt. That is
    # what isolates this from the identical-observation rule, which would
    # otherwise catch the case first and prove nothing about rewording.
    for n in range(6):
        (gateway.workspace / f"note{n}.txt").write_text(f"note {n}", encoding="utf-8")
    budgets = {**AgentSettings().budget_snapshot(), "max_step_tool_dispatches": 3, "max_steps": 12}
    task = new_task(database, budgets=budgets, goal="Read note.txt")
    reads = [
        {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": f"note{n}.txt"}}
        for n in range(4)
    ]
    fake = FakeLLM(dimension=8)
    fake.add_structured_sequence(PLAN_SCHEMA_NAME, [READ_PLAN] * 4)
    # The fourth read is refused — the tool is withdrawn by then — and the
    # in-place retry takes the next response, which is the move the refusal
    # names.
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [*reads, {"decision": "complete_step"}, {"decision": "finish", "result": "read them"}],
    )

    await drive(runtime, fake, task.task_id, iterations=10)

    dispatched = [a.tool_id for a in tasks.list_actions(database, task.task_id)]
    assert len(dispatched) <= 3, (
        f"a step must stop re-deciding one tool at its limit, got {len(dispatched)} dispatches"
    )
    assert any(
        event.type == "loop_detected"
        and event.payload.get("reason") == "step_tool_repetition"
        and event.payload.get("tool_id") == "read_file"
        for event in events.list_events(database)
    ), "the stop must be recorded, naming the tool it applies to"


@pytest.mark.parametrize(
    ("budget", "limit"),
    [("max_steps", 2), ("max_tool_calls", 1), ("max_consecutive_failures", 1)],
)
async def test_every_budget_terminates_the_task_with_a_recorded_reason(runtime, budget, limit):
    database, _, _ = runtime
    read = {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}}
    bad = {"decision": "call_tool", "tool_id": "run_shell", "arguments": {}}
    fake = scripted(repeat=bad if budget == "max_consecutive_failures" else read)
    task = new_task(database, budgets={**AgentSettings().budget_snapshot(), budget: limit})

    final = await drive(runtime, fake, task.task_id, iterations=12)

    assert final.status in tasks.TERMINAL_STATUSES | {"waiting_for_user"}
    assert final.result, "a terminated task must say why"


async def test_a_task_past_its_deadline_is_expired_at_the_next_boundary(runtime):
    """§6.1: a deadline reaches any non-terminal task at a boundary."""
    database, _, _ = runtime
    fake = scripted(decisions=[{"decision": "finish", "result": "done"}])
    task = new_task(database, budgets={**AgentSettings().budget_snapshot(), "task_deadline_s": 1})
    with database.connect() as connection:
        connection.execute(
            "UPDATE tasks SET deadline_at = '2020-01-01T00:00:00Z' WHERE task_id = ?",
            (task.task_id,),
        )

    final = await drive(runtime, fake, task.task_id)

    assert final.status == "expired"


async def test_a_cancelled_task_stops_at_its_next_boundary(runtime):
    database, _, _ = runtime
    fake = scripted(decisions=[{"decision": "finish", "result": "done"}])
    task = new_task(database)
    tasks.cancel(database, task.task_id, trace_id=TRACE)

    final = await drive(runtime, fake, task.task_id)

    assert final.status == "cancelled"
    assert tasks.list_actions(database, task.task_id) == []
