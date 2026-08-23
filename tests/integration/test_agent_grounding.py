"""The model never gets to invent a result (invariant 5).

Driven by scripted fake-model decisions against a real store, real registry,
and real gateway. What is asserted is the machine's shape — the task's
terminal state, the actions and observations recorded, the events
persisted — not the model's wording.

Split out of `test_agent_flow.py` on 2026-08-23 (§T2): this file owns the
refusal-and-repair paths — a denied call, a malformed decision, an evidence
path that is merely premature versus one that is truly dead, and a plan
rejected for an unrepairable shape.
"""

from __future__ import annotations

import pytest

from harness.agent import plan
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import ContextSettings
from harness.llm.client import StructuredOutputError
from harness.llm.fake import FakeLLM
from harness.store import events, tasks
from tests.support.agent_flow import READ_PLAN, TRACE, drive, new_task, scripted


@pytest.mark.parametrize(
    ("decision", "recorded"),
    [
        (
            {"decision": "call_tool", "tool_id": "run_shell", "arguments": {"cmd": "rm -rf /"}},
            "action_denied",
        ),
        (
            {"decision": "call_tool", "tool_id": "read_file", "arguments": {"nonsense": True}},
            "action_denied",
        ),
        ({"decision": "not_a_decision"}, "invalid_decision_output"),
    ],
)
async def test_a_refused_decision_is_recorded_and_never_fabricated(runtime, decision, recorded):
    """Nothing is invented, no action row exists for a call that never
    happened, and the refusal reaches the audit log under a type that says
    which kind of refusal it was."""
    database, _, _ = runtime
    fake = scripted(repeat=decision)
    task = new_task(database)

    final = await drive(runtime, fake, task.task_id)

    assert tasks.list_actions(database, task.task_id) == []
    assert final.spent["consecutive_failures"] >= 1, "a refusal must count as a strike"
    assert [e for e in events.list_events(database) if e.type == recorded]


async def test_one_malformed_output_is_repaired_in_place_and_two_are_a_strike(runtime):
    """The decision node re-prompts once with repair guidance before giving
    up. A single unparseable output is therefore absorbed silently — the
    right behavior, since re-asking is cheaper than a strike — while a
    second consecutive one is recorded and counted.

    Either way nothing is fabricated: no action row exists for a decision
    the model never successfully produced.
    """
    database, _, _ = runtime
    repaired = FakeLLM(dimension=8)
    repaired.add_structured(PLAN_SCHEMA_NAME, READ_PLAN)
    repaired.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [
            StructuredOutputError("malformed"),
            {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}},
            {"decision": "complete_step"},
            {"decision": "finish", "result": "Recovered."},
        ],
    )
    task = new_task(database)

    final = await drive(runtime, repaired, task.task_id)

    assert final.status == "completed"
    assert len(tasks.list_actions(database, task.task_id)) == 1
    assert not [e for e in events.list_events(database) if e.type == "invalid_decision_output"]

    # Both attempts fail: now it is a recorded strike, and still no action.
    persistent = FakeLLM(dimension=8)
    persistent.add_structured(PLAN_SCHEMA_NAME, READ_PLAN)
    persistent.fail_structured(DECISION_SCHEMA_NAME)
    stuck = new_task(database, goal="Read note.txt again")

    await drive(runtime, persistent, stuck.task_id, iterations=2)

    strikes = [e for e in events.list_events(database) if e.type == "invalid_decision_output"]
    assert strikes
    assert strikes[0].payload["reason"] == "invalid_json"
    assert tasks.list_actions(database, stuck.task_id) == []


async def test_a_criterion_waiting_on_an_uncalled_tool_is_repaired_by_calling_it(runtime):
    """A multi-tool step reaches "evidence path does not resolve" the moment its
    *first* tool returns, long before the criteria belonging to its other tools
    could hold. The refusal must treat that as not-yet-decidable and name the
    tool still to call.

    Telling the model the criterion "can never hold" instead sends it to
    `revise_plan`, and the only repair the message offers — rewriting the
    evidence path — cannot work, because the path was right and the tool was
    simply not called yet. task_91235450 spent all three revisions that way and
    died with its answer already in hand (2026-07-28).
    """
    database, _, _ = runtime
    two_tool_plan = {
        "steps": [
            {
                "description": "Read the note and measure it",
                "tools": ["read_file", "file_info"],
                "completion_criteria": [
                    {
                        "text": "Read succeeded",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    },
                    {
                        "text": "file_info reports the size",
                        "verification": "observational",
                        "evidence": "latest.output.size_bytes",
                    },
                ],
            }
        ]
    }
    fake = scripted(
        plan=two_tool_plan,
        decisions=[
            {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}},
            # Premature: `size_bytes` is file_info's field, and file_info has
            # not run. The step is completable, just not yet.
            {"decision": "complete_step"},
            {"decision": "call_tool", "tool_id": "file_info", "arguments": {"path": "note.txt"}},
            {"decision": "complete_step"},
            {"decision": "finish", "result": "The note says hello and is 5 bytes."},
        ],
    )
    task = new_task(database)

    final = await drive(runtime, fake, task.task_id, iterations=8)

    refusals = [e for e in events.list_events(database) if e.type == "decision_refused"]
    assert refusals, "completing before the second tool ran must be refused"
    detail = refusals[0].payload["failures"][0]["detail"]
    assert "file_info" in detail, "the refusal must name the tool that has not run"
    assert "can never hold" not in detail, (
        "a criterion waiting on an uncalled tool is not unsatisfiable; calling it repairs the step"
    )

    # The invariant that matters: calling the tool finished the step. No
    # revision was needed, and the plan the model wrote survived intact.
    assert final.status == "completed"
    assert final.spent["revisions"] == 0
    assert [action.tool_id for action in tasks.list_actions(database, task.task_id)] == [
        "read_file",
        "file_info",
    ]


async def test_an_asserted_only_conditional_step_gets_an_actionable_plan_repair(runtime):
    """A conditional mutation naturally tempts the planner to put its
    judgment in a standalone no-tool step. Adding an evidence field while
    leaving that criterion asserted does not repair P3, and a no-tool step
    cannot produce a ``latest`` receipt in any case.

    The rejection must identify that exact shape and explain the structural
    repair. Otherwise the one allowed retry repeats the invalid step, as both
    attempts did for task_57c70cda (2026-07-28).
    """
    database, registry, _ = runtime
    asserted_conditional = {
        "steps": [
            {
                "description": "Read the note",
                "tools": ["read_file"],
                "completion_criteria": [
                    {
                        "text": "The note content is available",
                        "verification": "observational",
                        "evidence": "latest.output.content",
                    }
                ],
            },
            {
                "description": "Decide whether the note says hello",
                "tools": [],
                "completion_criteria": [
                    {
                        "text": "The condition has been assessed",
                        "verification": "asserted",
                        "evidence": "latest.output.content",
                    }
                ],
            },
            {
                "description": "Write the result if the condition holds",
                "tools": ["write_file"],
                "completion_criteria": [
                    {
                        "text": "The write succeeded",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            },
        ]
    }
    repaired = {
        "steps": [
            {
                "description": "Read the note and decide whether it says hello",
                "tools": ["read_file"],
                "completion_criteria": [
                    {
                        "text": "The note content is available",
                        "verification": "observational",
                        "evidence": "latest.output.content",
                    },
                    {
                        "text": "The condition has been assessed",
                        "verification": "asserted",
                    },
                ],
            },
            {
                "description": "Write the result if the condition holds",
                "tools": ["write_file"],
                "completion_criteria": [
                    {
                        "text": "The write succeeded",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            },
        ]
    }
    fake = FakeLLM(dimension=8)
    fake.add_structured_sequence(PLAN_SCHEMA_NAME, [asserted_conditional, repaired])
    task = new_task(database, goal="If note.txt says hello, write result.txt")
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)

    committed = await plan.produce(
        database,
        fake,
        registry,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id=TRACE,
    )

    rejection = next(
        event for event in events.list_events(database) if event.type == "plan_rejected"
    )
    assert rejection.payload["offending_steps"] == [
        {
            "declared_tools": [],
            "step_number": 2,
            "verification_classes": ["asserted"],
        }
    ]
    assert "no tools" in rejection.payload["repair"]
    assert "leaving verification as asserted" in rejection.payload["repair"]
    assert len(tasks.get_steps(database, committed.plan_id)) == 2


async def test_a_dead_evidence_path_is_answered_with_every_receipt_the_step_earned(runtime):
    """Once every declared tool has run, a path that resolves nowhere really is
    unsatisfiable — and the alternatives offered must be the ones the evaluator
    would accept. It resolves `latest.<path>` against the whole step, newest
    first, precisely so a step may mix tools with different envelopes, so an
    offer built from the newest receipt alone silently withholds the earlier
    tool's fields.
    """
    database, _, _ = runtime
    two_tool_plan = {
        "steps": [
            {
                "description": "Read the note and measure it",
                "tools": ["read_file", "file_info"],
                "completion_criteria": [
                    {
                        "text": "The note names its author",
                        "verification": "observational",
                        "evidence": "latest.output.author",
                    }
                ],
            }
        ]
    }
    fake = scripted(
        plan=two_tool_plan,
        decisions=[
            {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}},
            {"decision": "call_tool", "tool_id": "file_info", "arguments": {"path": "note.txt"}},
            {"decision": "complete_step"},
            # The criterion really is dead, so `finish` would be refused while
            # the step stays incomplete. Giving up is the legal terminal move.
            {"decision": "fail", "message": "The note carries no author field."},
        ],
    )
    task = new_task(database)

    await drive(runtime, fake, task.task_id, iterations=8)

    refusals = [e for e in events.list_events(database) if e.type == "decision_refused"]
    assert refusals
    detail = refusals[0].payload["failures"][0]["detail"]
    assert "can never hold" in detail, "every declared tool has run, so this one really is dead"
    # file_info ran last; read_file's fields must survive in the offer anyway.
    assert "latest.output.size_bytes" in detail
    assert "latest.output.content" in detail
