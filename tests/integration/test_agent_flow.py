"""The agent loop as a state machine (invariants 4 and 5).

Driven by scripted fake-model decisions against a real store, real registry,
and real gateway. What is asserted is the machine's shape — the task's
terminal state, the actions and observations recorded, the events
persisted — not the model's wording.

Every budget must terminate the task in a legal state with a recorded
reason. A loop that runs forever is the failure this file exists to prevent.

Over the directory's agent-loop allocation by one on 2026-08-07 for invariant
13: terminating on a budget is not the same guarantee as spending that budget
on progress, and the second had no coverage.
"""

from __future__ import annotations

import pytest

from harness.agent import plan, validators
from harness.agent.execution import write_preconditions
from harness.agent.loop import run_iteration
from harness.agent.schema import (
    DECISION_SCHEMA_NAME,
    EXECUTION_CONTRACT,
    PLAN_SCHEMA,
    PLAN_SCHEMA_NAME,
)
from harness.config import AgentSettings, ContextSettings
from harness.llm.client import StructuredOutputError, TruncatedOutputError
from harness.llm.fake import FakeLLM
from harness.store import events, tasks
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry, ToolSpec

TRACE = "trace_agent"
READ_PLAN = {
    "steps": [
        {
            "description": "Read the note",
            "tools": ["read_file"],
            "completion_criteria": [
                {"text": "Read succeeded", "verification": "observational", "evidence": "latest.ok"}
            ],
        }
    ]
}


LIST_PLAN = {
    "steps": [
        {
            "description": "List the workspace",
            "tools": ["list_directory"],
            "completion_criteria": [
                {"text": "Listed", "verification": "observational", "evidence": "latest.ok"}
            ],
        }
    ]
}


@pytest.fixture
def runtime(database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "note.txt").write_text("hello", encoding="utf-8")
    registry = build_registry(write_file_max_bytes=262144)
    return database, registry, ToolGateway(database, registry, workspace)


def new_task(database, budgets=None, goal="Read note.txt"):
    return tasks.create(
        database,
        goal=goal,
        budgets=budgets or AgentSettings().budget_snapshot(),
        trace_id=TRACE,
        enqueue=False,
    )


async def drive(runtime, fake, task_id, *, iterations=6):
    """Run iterations until the task reaches a terminal state."""
    database, registry, gateway = runtime
    for _ in range(iterations):
        if tasks.get(database, task_id).status in tasks.TERMINAL_STATUSES:
            break
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task_id,
            context_settings=ContextSettings(),
            trace_id=TRACE,
        )
    return tasks.get(database, task_id)


def scripted(plan=None, decisions=(), repeat=None):
    """A fake model with a standing plan and either a decision script or one
    decision it repeats forever.

    The plan is a standing response rather than a queued one because the loop
    legitimately re-plans — on a revision, or after a loop is detected — and a
    test about decisions should not fail on plan exhaustion.
    """
    fake = FakeLLM(dimension=8)
    fake.add_structured(PLAN_SCHEMA_NAME, plan or READ_PLAN)
    if repeat is not None:
        fake.add_structured(DECISION_SCHEMA_NAME, repeat)
    else:
        fake.add_structured_sequence(DECISION_SCHEMA_NAME, list(decisions))
    return fake


# --------------------------------------------------------------------------
# The happy path
# --------------------------------------------------------------------------


async def test_a_read_only_sequence_completes_with_its_actions_recorded(runtime):
    database, _, _ = runtime
    fake = scripted(
        decisions=[
            {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}},
            {"decision": "complete_step"},
            {"decision": "finish", "result": "The note says hello."},
        ]
    )
    task = new_task(database)

    completed = await drive(runtime, fake, task.task_id)

    assert completed.status == "completed"
    assert completed.result == "The note says hello."
    actions = tasks.list_actions(database, task.task_id)
    assert [action.status for action in actions] == ["completed"]
    assert actions[0].receipt["ok"] is True
    assert {"plan_committed", "action_dispatched", "action_completed"} <= {
        event.type for event in events.list_events(database)
    }


async def test_the_execution_contract_leads_every_decision_prompt(runtime):
    """The contract is the stable prefix of the decision call. If it stops
    leading, the model is being asked a different question than the one the
    schema constrains."""
    database, _, _ = runtime
    fake = scripted(repeat={"decision": "finish", "result": "Nothing to do."})
    task = new_task(database)

    # Planning happens first; the decision call comes on the next iteration.
    await drive(runtime, fake, task.task_id, iterations=2)

    decision_calls = [c for c in fake.structured_calls if c[0] == DECISION_SCHEMA_NAME]
    assert decision_calls
    assert decision_calls[0][1][0]["content"].startswith(EXECUTION_CONTRACT)
    assert "`truncated: true` is only a prefix and cannot prove absence" in EXECUTION_CONTRACT


async def test_the_planning_call_offers_no_callable_signatures(runtime):
    """Planning names tools; it never calls one, so its callable set is empty.

    `plan.py` passed `registry.schemas(allowed_tools)` — a signature for every
    tool authorized for the goal — to a call that has no active step and writes
    no arguments. Measured against the live registry on 2026-08-15 that was
    4,504 tokens of a 13,393-token plan prompt, 34 tools described where the
    committed plan named 3, and 11.2s of cold prefill on task_aa4f446e.

    Empty rather than absent: §6.2's verbatim contract already defines this
    case — "an empty TOOL SCHEMAS list only means the current step may not call
    a tool" — and points capability questions at the catalog, so the sentence
    still resolves against something. §6.3's "the prompt and schema carry the
    same exact allowlist" is unaffected and asserted here: the allowlist reaches
    the planner by identity, which is what naming a tool takes. Signatures are
    what calling one takes, and that is the decision loop's job.
    """
    database, _, _ = runtime
    fake = scripted(repeat={"decision": "finish", "result": "Nothing to do."})
    task = new_task(database)

    await drive(runtime, fake, task.task_id, iterations=1)

    plan_calls = [c for c in fake.structured_calls if c[0] == PLAN_SCHEMA_NAME]
    assert plan_calls, "the fixture must actually reach a planning call"
    prompt = "\n\n".join(message["content"] for message in plan_calls[0][1])

    assert "[TOOL SCHEMAS callable_for_active_step=true]\n[]" in prompt
    # A signature that leaked through would bring its parameters with it.
    assert "input_schema" not in prompt and "properties" not in prompt
    # The allowlist itself still reaches the planner, by identity.
    assert "read_file" in prompt and "web_search" not in prompt.split("[PLAN]")[0]


async def test_asking_the_user_parks_the_task_rather_than_guessing(runtime):
    database, _, _ = runtime
    fake = scripted(decisions=[{"decision": "ask_user", "message": "Which note did you mean?"}])
    task = new_task(database)

    parked = await drive(runtime, fake, task.task_id)

    assert parked.status == "waiting_for_user"
    assert "Which note did you mean?" in parked.result


# --------------------------------------------------------------------------
# The model never gets to invent a result
# --------------------------------------------------------------------------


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


# --------------------------------------------------------------------------
# Bounded termination
# --------------------------------------------------------------------------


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


# --------------------------------------------------------------------------
# Resumption
# --------------------------------------------------------------------------


async def test_an_interrupted_iteration_resumes_without_repeating_work(runtime):
    """Re-entering the loop after the process stopped must continue the same
    task rather than restarting it or duplicating its work."""
    database, _, _ = runtime
    fake = scripted(
        decisions=[
            {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}},
            {"decision": "complete_step"},
            {"decision": "finish", "result": "The note says hello."},
        ]
    )
    task = new_task(database)

    # One iteration only, then stop as a dying worker would.
    await run_iteration(
        database,
        fake,
        build_registry(write_file_max_bytes=262144),
        runtime[2],
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id=TRACE,
    )
    mid = tasks.get(database, task.task_id)
    assert mid.status not in tasks.TERMINAL_STATUSES
    assert mid.pending_action_id is None, "resumption must not inherit a stale in-flight action"

    final = await drive(runtime, fake, task.task_id)

    assert final.status == "completed"
    assert len(tasks.list_actions(database, task.task_id)) == 1, "resumption re-ran the tool"


async def test_a_false_precondition_never_leaves_the_side_effect_as_the_only_legal_move(runtime):
    """A conditional mutation whose condition turned out false must be
    abandonable. The step declares only the mutating tool, so the missing
    observation is real — but "call the tool" is the wrong repair, and it is
    the only one the refusal used to name.

    task_9271cd17 asked for a calendar event only if the weather was nice.
    The model judged the weather bad, tried to close the step, and was told to
    call ``mcp.gcal.create_event`` before completing it. It complied. A real
    event was created on the operator's calendar, and the task then reported
    that it had created nothing (2026-07-29).
    """
    database, _, _ = runtime
    conditional_write = {
        "steps": [
            {
                "description": "Read the note and decide whether it says goodbye",
                "tools": ["read_file"],
                "completion_criteria": [
                    {
                        "text": "Read succeeded",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    },
                    {
                        "text": "Whether the note says goodbye has been assessed",
                        "verification": "asserted",
                    },
                ],
            },
            {
                "description": "If the note says goodbye, write the farewell file",
                "tools": ["write_file"],
                "completion_criteria": [
                    {
                        "text": "If the note says goodbye, the farewell file is written",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            },
        ]
    }
    fake = scripted(
        plan=conditional_write,
        decisions=[
            {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}},
            {"decision": "complete_step"},
            # The note says "hello", not "goodbye". The condition is false, so
            # the write must not happen — but the step's only tool is the write.
            {"decision": "complete_step"},
        ],
    )
    task = new_task(database, goal="Read note.txt and write farewell.txt if it says goodbye")

    await drive(runtime, fake, task.task_id, iterations=4)

    refusals = [e for e in events.list_events(database) if e.type == "decision_refused"]
    assert refusals, "closing a side-effect step with no observation must still be refused"
    detail = refusals[0].payload["failures"][0]["detail"]
    assert "revise_plan" in detail, (
        "a step whose only remaining tool mutates the world must offer abandonment; "
        "naming the tool alone is what produced the uncommanded write in task_9271cd17"
    )

    # The invariant: the refusal never leaves performing the side effect as the
    # only way forward, and no write is dispatched to satisfy a criterion.
    assert [action.tool_id for action in tasks.list_actions(database, task.task_id)] == [
        "read_file"
    ], "the mutation must never be dispatched to satisfy a criterion"


@pytest.mark.parametrize(
    ("invalid_validator", "expected_rule"),
    [
        ("calendar_event_created", "P2_VALIDATOR_REGISTERED"),
        ("file_exists()", "P2_VALIDATOR_CALL"),
        (
            "observation_equals(target, latest.output.iso8601, 2026-08-21T13:00:00-04:00)",
            "P2_VALIDATOR_CALL",
        ),
        (
            "observation_equals(latest, latest.output.iso8601, 2026-08-21T13:00:00-04:00)",
            "P2_VALIDATOR_CALL",
        ),
    ],
)
async def test_an_invalid_validator_is_rejected_with_the_shape_it_could_have_used(
    runtime, invalid_validator, expected_rule
):
    """A named validator whose call can never resolve is not a valid plan.

    This covers the closed name set that killed task_767bf643 and the distinct
    call-shape fault from task_5cb59381: its two successful `next_occurrence`
    receipts were invisible because the committed validator used the signature
    placeholder `target` as an action ID and repeated `latest` in the path.
    Both faults must be rejected before a plan or tool action commits, with the
    one allowed retry told the exact legal shape.
    """
    database, registry, _ = runtime
    invalid = {
        "steps": [
            {
                "description": "Read the note",
                "tools": ["read_file"],
                "completion_criteria": [
                    {
                        "text": "The note exists",
                        "verification": "deterministic",
                        "validator": invalid_validator,
                    }
                ],
            }
        ]
    }
    fake = FakeLLM(dimension=8)
    fake.add_structured_sequence(PLAN_SCHEMA_NAME, [invalid, READ_PLAN])
    task = new_task(database, goal="Read note.txt")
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
    assert rejection.payload["rule_id"] == expected_rule
    assert rejection.payload["rejected_validator"] == invalid_validator
    if expected_rule == "P2_VALIDATOR_REGISTERED":
        assert rejection.payload["registered_validators"] == [
            "file_contains(path, text)",
            "file_exists(path)",
            "observation_equals(target, path, expected)",
            "observation_field_true(target, path)",
        ]
        # The repair that actually applies to a tool result, since three of the
        # four validators are file checks and the fourth needs a receipt path.
        assert "observational" in rejection.payload["repair"]
    else:
        assert "observation_equals(latest, output.iso8601" in rejection.payload["repair"]
    assert committed is not None


def test_every_criterion_the_plan_schema_permits_is_one_the_validator_accepts(runtime):
    """The grammar and `validate_plan` must agree on what a criterion is.

    `evidence` and `validator` were optional in the plan schema while
    `validate_plan` required each of them for its verification class, so the
    minimal observational criterion the grammar allowed — text and
    verification, no evidence — was a shape the model could emit and commit
    could only reject. It was the single most common rejection on the live
    deployment: 16 of 35 between 2026-07-25 and 08-08, each one spending a
    whole extra planning call to say what the grammar could have refused to
    generate.

    Stated as closure rather than as one bad example, so the two artifacts
    cannot drift apart again: build the minimal criterion each schema branch
    permits and require that commit accepts every one of them.
    """
    database, registry, _ = runtime
    task = new_task(database)

    for criterion in _minimal_criteria_the_schema_permits():
        steps = [
            {
                "description": "Read the note",
                "tools": ["read_file"],
                "completion_criteria": [criterion],
            }
        ]
        # No rejection: a shape the grammar can produce is a shape commit takes.
        plan.validate_plan(steps, task=task, registry=registry)


def _minimal_criteria_the_schema_permits() -> list[dict[str, str]]:
    """Every criterion the plan grammar can emit, carrying only required fields.

    Reads the branches out of the schema rather than restating them, so a
    branch added later is covered without touching the test.
    """
    item = PLAN_SCHEMA["properties"]["steps"]["items"]["properties"]["completion_criteria"]["items"]
    filler = {
        "text": "The note was read",
        "validator": "file_exists('note.txt')",
        "evidence": "latest.ok",
    }
    minimal: list[dict[str, str]] = []
    for branch in item.get("oneOf", [item]):
        verification = branch["properties"]["verification"]
        for value in verification.get("enum") or [verification["const"]]:
            minimal.append(
                {
                    field: value if field == "verification" else filler[field]
                    for field in branch["required"]
                }
            )
    return minimal


def test_the_planner_is_told_which_validators_exist():
    """Prevention, not just recovery: the closed set belongs in the prompt.

    Asserted against the whole assembled prompt rather than one message, so
    that where the rules ride stays an implementation choice. Hoisting them
    into the cached system block was tried and reverted on 2026-08-08; this
    test would not have had to change either way.
    """
    prompt = _planner_prompt(["read_file"])

    assert "observation_field_true(target, path)" in prompt
    assert "observation_equals(latest, output.iso8601" in prompt
    assert "must not start with latest." in prompt
    for name in validators.REGISTERED:
        assert name in prompt


def test_http_observation_guidance_keeps_status_outside_the_body():
    prompt = _planner_prompt(["web_search"])

    assert "latest.output.status_code" in prompt
    assert "latest.output.body.<field>" in prompt
    assert "latest.output.body.results" in prompt
    assert "latest.output.body.status_code" not in prompt


def _planner_prompt(allowed_tools, **kwargs) -> str:
    """Everything a planning call puts in front of the model, concatenated."""
    from harness.agent.context import assemble_agent_context

    messages = assemble_agent_context(
        settings=ContextSettings(),
        task=_planner_prompt_task(),
        steps=[],
        tool_schemas=[],
        capability_catalog=[],
        core_memory=None,
        retrieved_memories=None,
        observations=[],
        instruction=plan.build_plan_instruction(allowed_tools, **kwargs),
    )
    return "\n\n".join(message["content"] for message in messages)


def _planner_prompt_task():
    return tasks.Task(
        task_id="task_1",
        goal="goal",
        status="planning",
        session_id=None,
        plan_id="plan_1",
        pending_action_id=None,
        budgets={"max_steps": 20, "max_tool_calls": 30, "max_plan_revisions": 3},
        spent={},
        result=None,
        deadline_at="2026-08-08T23:00:00Z",
        created_at="2026-08-08T22:00:00Z",
        updated_at="2026-08-08T22:00:00Z",
        version=1,
        origin="api",
    )


@pytest.mark.parametrize(
    ("rule", "steps"),
    [
        ("P4_STEP_BUDGET", []),
        ("P4_TOKEN_BUDGET", [{**READ_PLAN["steps"][0], "description": "Read the note. " * 400}]),
        (
            "P2_VALIDATOR_REGISTERED",
            [
                {
                    **READ_PLAN["steps"][0],
                    "completion_criteria": [
                        {"text": "x", "verification": "deterministic", "validator": "invented"}
                    ],
                }
            ],
        ),
        (
            "P2_VALIDATOR_CALL",
            [
                {
                    **READ_PLAN["steps"][0],
                    "completion_criteria": [
                        {
                            "text": "x",
                            "verification": "deterministic",
                            "validator": "observation_equals(target, latest.output.iso8601, x)",
                        }
                    ],
                }
            ],
        ),
    ],
)
def test_a_rejection_always_names_the_repair_and_not_only_the_rule(runtime, rule, steps):
    """The invariant behind the recurring budget-exhausted deaths.

    `produce` retries once, feeding the rejection detail back to the planner.
    A rejection carrying only a rule id spends that retry on a guess, so the
    task dies having learned nothing — the pattern behind task_af4d4db8,
    task_57c70cda, and task_767bf643. Every rejection a planner can provoke
    must say what would be accepted instead.
    """
    database, registry, _ = runtime
    task = new_task(database)

    with pytest.raises(plan.PlanRejected) as rejected:
        plan.validate_plan(steps, task=task, registry=registry)

    assert rejected.value.rule_id == rule
    repair = rejected.value.detail.get("repair")
    assert repair, "a bare rule id leaves the one allowed retry nothing to act on"


def _search_registry() -> ToolRegistry:
    """The builtin registry plus the four ratified MCP search/fetch tools."""
    registry = build_registry(write_file_max_bytes=262144)
    for server, tool in (
        ("cloudflare", "search"),
        ("exa", "search"),
        ("exa", "get_contents"),
        ("firecrawl", "search"),
        ("firecrawl", "scrape"),
    ):
        registry.register_dynamic(
            server,
            ToolSpec(
                tool_id=f"mcp.{server}.{tool}",
                description=f"{server} {tool}",
                input_schema={"type": "object", "additionalProperties": False, "properties": {}},
                handler=lambda *_: None,
                side_effect_level="external",
                confirmation_policy="always",
                provider=f"MCP server {server}",
                hosts=("local-process",),
                data_categories=("tool arguments",),
                mcp_server_id=f"server_{server}",
                mcp_tool_name=tool,
            ),
        )
    return registry


@pytest.mark.parametrize("search_tool", plan._SEARCH_TOOLS)
def test_every_search_step_is_given_a_way_to_fetch_what_it_finds(search_tool):
    """A search step with no fetch tool has no legal next move.

    Search returns titles, URLs, and snippets; judging "is the weather nice at
    8pm" needs the page. `augment_fetch_steps` was written for `web_search` and
    the two MCP *fetch* tools, so a step planned with an MCP *search* tool
    alone matched nothing and got no fallback. task_0a92419c (2026-07-29)
    reached for mcp.exa.get_contents, was denied `tool_not_allowed`, and gave
    up — the same shape as task_b71038ff, which the 2026-07-24 entry fixed only
    for `web_search`.
    """
    registry = _search_registry()
    steps = [
        {
            "description": "Find tomorrow's forecast",
            "tools": [search_tool],
            "completion_criteria": [
                {"text": "Results", "verification": "observational", "evidence": "latest.ok"}
            ],
        }
    ]

    plan.augment_fetch_steps(steps, registry=registry, allowed_tools=set(registry.tool_ids()))

    assert set(steps[0]["tools"]) >= {search_tool, *plan._FETCH_FALLBACK_TOOLS}


def test_a_search_step_is_left_alone_when_fetching_is_already_its_own_stage():
    """Augmentation must not collapse a planner's deliberate two-stage shape."""
    registry = _search_registry()
    steps = [
        {"description": "Search", "tools": ["mcp.exa.search"], "completion_criteria": []},
        {"description": "Fetch", "tools": ["mcp.exa.get_contents"], "completion_criteria": []},
    ]

    plan.augment_fetch_steps(steps, registry=registry, allowed_tools=set(registry.tool_ids()))

    assert steps[0]["tools"] == ["mcp.exa.search"]


def test_an_augmented_search_step_keeps_a_criterion_every_backend_can_satisfy():
    """Augmentation adds interchangeable backends; the criteria must follow.

    `_normalize_content_fetch_criteria` exists for exactly this and its
    docstring names the failure — "a provider-specific path makes the step
    impossible to complete after a successful alternate call" — but it ran only
    under `not searches`, and augmentation also fires on steps that declare a
    search tool. Those skipped it. task_a9fdd87e (2026-08-15) wrote
    `latest.output.mcp_result.results.0.text` for Exa, Exa's call failed,
    Firecrawl succeeded with `mcp_result.markdown`, and the step could no longer
    be completed by anything; it burned its revisions on
    `P5_REVISION_CHANGES_NOTHING` and parked. That step shape has occurred 27
    times since 2026-07-27.

    The search criterion is left alone: collapsing it to `latest.output` would
    let the step complete without ever verifying a URL was found, which is the
    check being weakened rather than the one being repaired.
    """
    registry = _search_registry()
    steps = [
        {
            "description": "Find and read the article",
            "tools": ["web_search", "mcp.exa.get_contents"],
            "completion_criteria": [
                {
                    "text": "Search returned a URL",
                    "verification": "observational",
                    "evidence": "latest.output.body.results.0.url",
                },
                {
                    "text": "The article page returned readable text",
                    "verification": "observational",
                    "evidence": "latest.output.mcp_result.results.0.text",
                },
            ],
        }
    ]

    plan.augment_fetch_steps(
        steps,
        registry=registry,
        allowed_tools=set(registry.tool_ids()),
        search_receipt_paths={"web_search": ["latest.output.body.results.0.url"]},
    )

    evidence = [c["evidence"] for c in steps[0]["completion_criteria"]]
    assert "latest.output.mcp_result.results.0.text" not in evidence, (
        "a path only one backend produces cannot gate a step any of them may serve"
    )
    assert "latest.output" in evidence, "the fetch criterion collapses to the common boundary"
    assert "latest.output.body.results.0.url" in evidence, (
        "the search criterion is satisfiable by the search receipt and must survive intact"
    )


def test_a_multi_backend_search_step_cannot_be_gated_on_one_backends_envelope(runtime):
    """The fetch case was normalized in 2026-07-27; the search case was not.

    `task_105d8803` (2026-08-17) planned one step holding four search tools
    across two receipt envelopes, and the model hedged the only way the schema
    lets it — the same criterion twice, once per envelope:

        ev='latest.output.body.results.0'        search returned at least one result
        ev='latest.output.mcp_result.results.0'  search returned at least one result

    `web_search` served the call, so the MCP path could never resolve, the step
    could never complete, and the task spent its revision budget and parked
    holding the answer. Three tasks died this way in one probe run.

    `_normalize_content_fetch_criteria` already fixes exactly this shape, but
    fires only when a step holds two *content-fetch* tools. Ambiguity comes
    from the envelopes a step's tools span, not from what the tools are for.
    """
    _, registry, _ = runtime
    steps = [
        {
            "description": "Search for the current weather",
            "tools": ["web_search", "mcp.exa.search"],
            "completion_criteria": [
                {
                    "text": "search returned at least one result",
                    "verification": "observational",
                    "evidence": "latest.output.body.results.0",
                },
                {
                    "text": "search returned at least one result",
                    "verification": "observational",
                    "evidence": "latest.output.mcp_result.results.0",
                },
            ],
        }
    ]

    plan.augment_fetch_steps(steps, registry=registry, allowed_tools=set(registry.tool_ids()))

    evidence = [c["evidence"] for c in steps[0]["completion_criteria"]]
    assert "latest.output.mcp_result.results.0" not in evidence, (
        "an MCP path cannot gate a step an HTTP tool may serve"
    )
    assert "latest.output.body.results.0" not in evidence, (
        "and neither can the HTTP path, once an MCP tool may serve it too"
    )
    assert "latest.output" in evidence, "collapse to the boundary every backend shares"
    texts = [(c["text"], c["evidence"]) for c in steps[0]["completion_criteria"]]
    assert len(texts) == len(set(texts)), "the per-envelope hedge is one criterion once merged"


def test_a_single_backend_step_keeps_its_own_envelope(runtime):
    """Collapsing is for ambiguity only; one tool means one knowable envelope.

    Over-collapsing weakens verification, which is the failure direction the
    2026-07-27 entry warned about. A step naming exactly one tool has exactly
    one receipt shape, so its deep path stays.
    """
    _, registry, _ = runtime
    steps = [
        {
            "description": "Read the file",
            "tools": ["read_file"],
            "completion_criteria": [
                {
                    "text": "the file was read",
                    "verification": "observational",
                    "evidence": "latest.output.content",
                }
            ],
        }
    ]

    plan.augment_fetch_steps(steps, registry=registry, allowed_tools=set(registry.tool_ids()))

    assert steps[0]["completion_criteria"][0]["evidence"] == "latest.output.content"


def test_the_plan_grammar_bounds_criteria_per_step():
    """Plan tokens are criteria count times scaffolding, not prose length.

    Measured 2026-08-17: a brevity rule cut description text 42% and criterion
    text 45% and bought an 11% token saving, because the model answered with
    *more* criteria (6 against 4) and each one's evidence path, verification
    class, and validator field cost more than its sentence. A grammar bound
    cannot be ignored the way an instruction can, and costs no prefill.
    """
    schema = plan._plan_schema(["read_file"])
    criteria = schema["properties"]["steps"]["items"]["properties"]["completion_criteria"]

    assert criteria["minItems"] == 1
    assert criteria["maxItems"] == 4


async def test_a_disallowed_tool_is_denied_with_the_tools_the_step_does_allow(runtime):
    """A denial that names only what was refused leaves nothing to act on.

    task_0a92419c returned a bare failure one decision after being told
    `tool_not_allowed`. The step's own tool list is the legal alternative and
    costs nothing to state.
    """
    database, registry, gateway = runtime
    fake = FakeLLM(dimension=8)
    fake.add_structured_sequence(PLAN_SCHEMA_NAME, [READ_PLAN])
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [{"decision": "call_tool", "tool_id": "write_file", "arguments": {}}],
    )
    task = new_task(database, goal="Read note.txt")
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    await plan.produce(
        database,
        fake,
        registry,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id=TRACE,
    )

    await run_iteration(
        database,
        fake,
        registry,
        gateway,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id=TRACE,
    )

    denial = next(e for e in events.list_events(database) if e.type == "action_denied")
    assert denial.payload["reason"] == "tool_not_allowed"
    assert denial.payload["allowed_tools"] == ["read_file"]


async def test_a_rejected_argument_is_denied_with_the_rule_it_broke(runtime):
    """The sibling of the test above, one branch later and for years unstated.

    `tool_admission` names the step's tools when the *tool* is refused, and said
    nothing at all when the *arguments* were. `list_directory` was denied
    `path_denied` three times in a row on identical arguments and died on
    `max_consecutive_failures` with zero tool calls (task_a8ec36d0, 2026-08-15;
    the same denial also stands at 2026-08-01 and 2026-07-20). Nothing in the
    payload told the model that workspace paths are relative, so the only move
    it had was the one already refused.
    """
    database, registry, gateway = runtime
    fake = FakeLLM(dimension=8)
    fake.add_structured_sequence(PLAN_SCHEMA_NAME, [LIST_PLAN])
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [{"decision": "call_tool", "tool_id": "list_directory", "arguments": {"path": "/etc"}}],
    )
    task = new_task(database, goal="List the workspace")
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    await plan.produce(
        database,
        fake,
        registry,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id=TRACE,
    )

    await run_iteration(
        database,
        fake,
        registry,
        gateway,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id=TRACE,
    )

    denial = next(e for e in events.list_events(database) if e.type == "action_denied")
    assert denial.payload["reason"] == "path_denied"
    assert denial.payload["parameter"] == "path"
    # The rule has to be actionable, not a restatement of the refusal.
    assert "." in denial.payload["rule"] and "relative" in denial.payload["rule"]


def test_a_side_effect_step_may_not_carry_the_condition_that_gates_it(runtime):
    """An asserted criterion on a mutation step is checked after the mutation.

    task_8d60dc18 (2026-07-29) planned "create_event" with the asserted
    criterion "Weather is determined to be nice and event is scheduled",
    claimed it true, and told the operator in the same breath that the weather
    would not be nice. The condition sat on the step it was supposed to gate,
    so it was evaluated only once the event already existed — the third
    uncommanded conditional mutation in two days.

    Asserted criteria are self-reported claims. On a side-effect step they can
    only ratify what already happened, so the gate has to live upstream, which
    is exactly where the conditional-side-effect rule already directs it.
    """
    database, registry, _ = runtime
    task = new_task(database, goal="If it is sunny, write result.txt")
    steps = [
        {
            "description": "Check the forecast",
            "tools": ["read_file"],
            "completion_criteria": [
                {"text": "Read", "verification": "observational", "evidence": "latest.ok"}
            ],
        },
        {
            "description": "Write the file if it is sunny",
            "tools": ["write_file"],
            "completion_criteria": [
                {"text": "Written", "verification": "observational", "evidence": "latest.ok"},
                {"text": "It is sunny and the file is written", "verification": "asserted"},
            ],
        },
    ]

    with pytest.raises(plan.PlanRejected) as rejected:
        plan.validate_plan(steps, task=task, registry=registry)

    assert rejected.value.rule_id == "P3_SIDE_EFFECT_GATE_PLACEMENT"
    assert rejected.value.detail["offending_step"] == 2
    assert "earlier" in rejected.value.detail["repair"]


def _registry_with_a_read_only_external_tool() -> ToolRegistry:
    """A search tool declared read-only, as `register_external_tools` declares it."""
    registry = ToolRegistry(allowed_hosts={"search.example.test"})
    registry.register(
        ToolSpec(
            tool_id="web_search",
            description="Search",
            input_schema={"type": "object", "properties": {}},
            handler=lambda *_: {"ok": True},
            side_effect_level="external",
            provider="Example",
            hosts=("search.example.test",),
            data_categories=("search query",),
            external_read_only=True,
        )
    )
    return registry


def test_an_external_read_is_not_a_mutation_gate(runtime):
    """A search has no effect an asserted criterion could ratify.

    `side_effect_level = "external"` covered reads and writes alike, so a
    `web_search` step carrying "the result names today's weather" was refused
    as a misplaced mutation gate — the rule that exists for `create_event`.
    It killed two of five weather tasks in the 2026-08-17 probe run, at
    planning, before any tool ran. Phase 4 §0 item 2 required exactly this
    coupling, so the split arrives as a spec amendment and an explicitly
    registered capability, in the shape `parallel_safe` established: declared
    at registration, never inferred from a name, a schema, or a provider hint.
    """
    database, _, _ = runtime
    registry = _registry_with_a_read_only_external_tool()
    task = new_task(database, goal="What is the weather today?")
    steps = [
        {
            "description": "Search for today's weather",
            "tools": ["web_search"],
            "completion_criteria": [
                {"text": "Searched", "verification": "observational", "evidence": "latest.ok"},
                {"text": "a result names today's weather", "verification": "asserted"},
            ],
        }
    ]

    plan.validate_plan(steps, task=task, registry=registry)


def test_a_read_only_step_still_owes_real_evidence(runtime):
    """Only the gate rule relaxes. The verifiability rule is about proof, not
    about effects, and a step that claims its own success without a receipt is
    exactly what it was written for.
    """
    database, _, _ = runtime
    registry = _registry_with_a_read_only_external_tool()
    task = new_task(database, goal="What is the weather today?")
    steps = [
        {
            "description": "Search for today's weather",
            "tools": ["web_search"],
            "completion_criteria": [
                {"text": "a result names today's weather", "verification": "asserted"}
            ],
        }
    ]

    with pytest.raises(plan.PlanRejected) as rejected:
        plan.validate_plan(steps, task=task, registry=registry)

    assert rejected.value.rule_id == "P3_SIDE_EFFECT_VERIFIABILITY"


def test_an_unclaimed_condition_upstream_blocks_the_side_effect(runtime):
    """The runtime half: a condition the model declined to claim must bite.

    Once the gate is upstream, completing that step without claiming its
    asserted criterion is the model saying the condition did not hold. The
    mutation downstream must then be refused rather than dispatched.
    """
    database, _registry, _ = runtime
    task = new_task(database, goal="If it is sunny, write result.txt")
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "Check the forecast and judge it",
                "tools": ["read_file"],
                "completion_criteria": [
                    {"text": "Read", "verification": "observational", "evidence": "latest.ok"},
                    {"text": "It is sunny", "verification": "asserted"},
                ],
            },
            {
                "description": "Write the file",
                "tools": ["write_file"],
                "completion_criteria": [
                    {"text": "Written", "verification": "observational", "evidence": "latest.ok"}
                ],
            },
        ],
        trace_id=TRACE,
    )
    first = tasks.active_step(database, task.task_id)
    # Completed while declining to claim "It is sunny": the condition is false.
    tasks.complete_step(database, task.task_id, first.step_id, trace_id=TRACE, claimed_criteria=[])

    mutation = tasks.active_step(database, task.task_id)
    assert not write_preconditions(database, tasks.get(database, task.task_id), mutation)


def test_a_claimed_condition_upstream_lets_the_side_effect_through(runtime):
    database, _registry, _ = runtime
    task = new_task(database, goal="If it is sunny, write result.txt")
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "Check the forecast and judge it",
                "tools": ["read_file"],
                "completion_criteria": [
                    {"text": "It is sunny", "verification": "asserted"},
                ],
            },
            {
                "description": "Write the file",
                "tools": ["write_file"],
                "completion_criteria": [
                    {"text": "Written", "verification": "observational", "evidence": "latest.ok"}
                ],
            },
        ],
        trace_id=TRACE,
    )
    first = tasks.active_step(database, task.task_id)
    tasks.complete_step(database, task.task_id, first.step_id, trace_id=TRACE, claimed_criteria=[0])

    mutation = tasks.active_step(database, task.task_id)
    assert write_preconditions(database, tasks.get(database, task.task_id), mutation)


# --------------------------------------------------------------------------
# A criterion-only revision must not orphan the work already done
# (task_075b3f2d, 2026-08-01)
# --------------------------------------------------------------------------


def test_a_step_that_permits_no_tool_may_not_be_checked_against_a_receipt(runtime):
    """An observational criterion on a tool-less step can never hold.

    `_missing_observation_detail` already says exactly this at evaluation time
    — "the step permits none, so an observational criterion can never hold
    here". By then the step is committed and the only remedy left is a plan
    revision, which mints fresh step ids and orphans the receipts, so the
    replacement is unobservable for the same reason and the next revision is
    identical. task_075b3f2d (2026-08-01) committed that step three times and
    died on max_plan_revisions after writing five real calendar events.

    Commit is the last point where the repair prompt still exists, so the
    unsatisfiable shape is rejected there instead.
    """
    database, registry, _ = runtime
    task = new_task(database)
    steps = [
        {
            "description": "Report that the events were created",
            "tools": [],
            "completion_criteria": [
                {
                    "text": "Barcelona event created",
                    "verification": "observational",
                    "evidence": "latest.output.mcp_result.event.event_id",
                }
            ],
        }
    ]

    with pytest.raises(plan.PlanRejected) as rejected:
        plan.validate_plan(steps, task=task, registry=registry)

    assert rejected.value.rule_id == "P2_EVIDENCE_NEEDS_A_TOOL"
    assert rejected.value.detail["repair"], "a bare rule id leaves the retry nothing to act on"


def test_a_revision_is_told_what_preserves_the_receipts_it_already_earned():
    """ "Preserve verified progress" does not say how, and how is not guessable.

    Lineage is keyed on description and tools, so a criterion-only repair keeps
    its receipts only if both are copied verbatim. The refusal that sends the
    model here says so; the planner instruction it then receives did not, and
    task_075b3f2d wrote its explanation of the fix into the description field —
    the one field it had to leave alone — losing all five receipts.
    """
    instruction = plan.build_plan_instruction(["read_file"], revision=True)

    assert "description" in instruction and "tools" in instruction
    assert "verbatim" in instruction


def test_the_planner_is_never_invited_to_write_a_step_that_runs_only_on_failure():
    """A fallback *step* is a step execution can never complete.

    Completing a step requires a receipt from that step; a step planned as
    "if the fetch fails, fall back to a web search" is written to be skipped,
    so when the primary lookup succeeds there is no legal move. task_1bbdc6b1
    (2026-08-17) scraped today's forecast in step 1, then spent every plan
    revision trying to dispose of step 2 and parked at
    `P5_REVISION_CHANGES_NOTHING` with the answer already in hand — three
    weather tasks the same day, none of which reached the user.

    The invitation was ours: the sufficiency rule offered "in the lookup step
    or in a fallback step". Alternative backends belong on the step they are
    alternatives for, where the tools array is an allow-set and
    `augment_fetch_steps` already puts every ratified one.
    """
    instruction = plan.build_plan_instruction(["web_search", "mcp.exa.get_contents"])

    assert "fallback step" not in instruction, "a fallback step cannot be completed"
    assert "allow-set" in instruction, "say why one step can hold every backend"
    assert "conditional on an earlier step failing" in instruction


async def test_an_empty_candidate_branch_has_one_actionable_recovery(runtime):
    """A metadata listing cannot silently become either success or no result.

    `task_4f03e4b5` listed Gmail metadata, then tried to complete the candidate-
    inspection step without reading either candidate. Its rejected raw plan is
    not stored, so the audit cannot show whether the first revision included
    the instructed no-tool report. The deterministic path was broken either
    way: when a revision does follow that instruction,
    `_compact_terminal_assertions` deletes the exact repair and validation sees
    completed work only (`P5_REVISION_PROGRESS`). The next production attempt
    restored the unchanged plan and parked on `P5_REVISION_CHANGES_NOTHING`.

    After that repair deployed, `task_2d7b26ec` reached the same empty branch
    and returned a bare `fail`. The decision validator supplied a placeholder
    reason and terminalized the task before the revision path could run. A
    reasonless terminal decision must instead receive the one bounded repair
    with the actionable no-match alternative.

    A terminal presentation stage is normally redundant with `finish`. Here it
    is the revision's only new work, so it must survive publication while the
    completed listing keeps its receipt lineage.
    """
    database, registry, gateway = runtime
    listing = {
        "description": "List candidate reservation files",
        "tools": ["list_directory"],
        "completion_criteria": [
            {
                "text": "Candidate metadata was listed",
                "verification": "observational",
                "evidence": "latest.ok",
            }
        ],
    }
    initial = {
        "steps": [
            listing,
            {
                "description": "For each reservation candidate, read its contents",
                "tools": ["read_file"],
                "completion_criteria": [
                    {
                        "text": "A candidate was inspected",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            },
        ]
    }
    repaired = {
        "steps": [
            listing,
            {
                "description": "Report that no qualifying reservation file was found",
                "tools": [],
                "completion_criteria": [
                    {
                        "text": "The no-match result is reported",
                        "verification": "asserted",
                    }
                ],
            },
        ]
    }
    fake = FakeLLM(dimension=8)
    fake.add_structured_sequence(PLAN_SCHEMA_NAME, [initial, repaired])
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [
            {
                "decision": "call_tool",
                "tool_id": "list_directory",
                "arguments": {"path": "."},
            },
            {"decision": "complete_step"},
            # No candidate applies. A bare terminal failure must be repaired
            # into the conditional branch's existing revision path.
            {"decision": "fail"},
            {"decision": "revise_plan"},
            {"decision": "complete_step"},
            {"decision": "finish", "result": "No reservation file was found."},
        ],
    )
    task = new_task(
        database,
        goal="Find reservation files in the workspace and read every matching file",
    )

    final = await drive((database, registry, gateway), fake, task.task_id, iterations=8)

    assert final.status == "completed"
    published = tasks.get_steps(database, final.plan_id)
    assert [step.description for step in published] == [
        listing["description"],
        "Report that no qualifying reservation file was found",
    ]
    assert [step.status for step in published] == ["completed", "completed"]
    assert [action.tool_id for action in tasks.list_actions(database, task.task_id)] == [
        "list_directory"
    ], "reporting an empty branch must not dispatch the inapplicable read"
    repair_prompts = [
        "\n".join(message["content"] for message in call[1])
        for call in fake.structured_calls
        if call[0] == DECISION_SCHEMA_NAME
        and any("previous decision was rejected" in message["content"] for message in call[1])
    ]
    assert len(repair_prompts) == 1
    assert "empty candidate set or false conditional is a result" in repair_prompts[0]


async def test_a_criterion_only_revision_leaves_the_step_ready_to_complete(runtime):
    """The repair the harness prescribes has to actually work.

    `load_observations` scoped observations to the current plan's step ids, and
    a revision mints fresh ids for every step, so *any* revision emptied
    `observed`: `active_step_ready` went false and the model was told nothing
    had been observed even when `equivalent_step_ids` resolved the receipt
    perfectly. Told its work had vanished, task_075b3f2d revised again rather
    than completing, three times, to the budget.
    """
    database, _, _ = runtime
    step = {"description": "Read the note", "tools": ["read_file"]}
    fake = FakeLLM(dimension=8)
    fake.add_structured_sequence(
        PLAN_SCHEMA_NAME,
        [
            # The dead evidence path that starts the whole sequence.
            {
                "steps": [
                    {
                        **step,
                        "completion_criteria": [
                            {
                                "text": "Read succeeded",
                                "verification": "observational",
                                "evidence": "latest.output.absent",
                            }
                        ],
                    }
                ]
            },
            # The prescribed repair: the criterion changes, the work does not.
            {
                "steps": [
                    {
                        **step,
                        "completion_criteria": [
                            {
                                "text": "Read succeeded",
                                "verification": "observational",
                                "evidence": "latest.ok",
                            }
                        ],
                    }
                ]
            },
        ],
    )
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [
            {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}},
            {"decision": "complete_step"},
            {"decision": "complete_step"},
            {"decision": "complete_step"},
            {"decision": "finish", "result": "The note says hello."},
        ],
    )
    task = new_task(database)

    final = await drive(runtime, fake, task.task_id, iterations=8)

    assert final.status == "completed"
    assert len(tasks.list_actions(database, task.task_id)) == 1, "the tool must not be re-called"
    plan_calls = [i for i, c in enumerate(fake.structured_calls) if c[0] == PLAN_SCHEMA_NAME]
    assert len(plan_calls) == 2, "the dead evidence path must provoke exactly one revision"
    after_revision = next(
        call
        for call in fake.structured_calls[plan_calls[1] + 1 :]
        if call[0] == DECISION_SCHEMA_NAME
    )
    prompt = "\n".join(message["content"] for message in after_revision[1])
    assert "mechanically satisfied by durable evidence" in prompt


async def test_a_truncated_plan_is_recorded_as_truncation_not_as_a_bad_schema(runtime):
    """A plan cut off by its token cap is not a plan that broke the schema.

    `tests/unit/` invariant 9 makes truncation distinguishable *at the model
    boundary* precisely because the remedies differ — raise the budget, or fix
    the schema. `plan.produce` then threw that distinction away: it caught
    `TruncatedOutputError` under the broader `except StructuredOutputError`,
    so every truncation was recorded as `P0_STRUCTURED_OUTPUT`, "structured
    output did not match the schema".

    That cost a live diagnosis on 2026-08-10. `task_60e1b620` died with two
    `P0_STRUCTURED_OUTPUT` rejections and zero revisions spent, which reads as
    a model emitting bad JSON; the plan schema was in fact never reached,
    because a reasoning model spent the whole 900-token cap thinking and
    returned empty content. The audit named the wrong subsystem, and the one
    lever that actually mattered — the token budget — appeared nowhere.

    What must hold: the rejection names truncation, and its repair text gives
    the model the only lever it owns, which is a shorter plan. The operator's
    lever is the budget, and it belongs in the payload where the audit can
    show it.
    """
    database, registry, _ = runtime
    fake = FakeLLM(dimension=8)
    fake.add_structured_sequence(
        PLAN_SCHEMA_NAME,
        [TruncatedOutputError("structured output for schema 'plan' was cut off"), READ_PLAN],
    )
    task = new_task(database)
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
    assert rejection.payload["rule_id"] == "P0_OUTPUT_TRUNCATED", (
        "a truncated plan was recorded as a schema failure, which sends the next "
        f"diagnosis at the wrong subsystem: {rejection.payload!r}"
    )
    assert "did not match the schema" not in str(rejection.payload)
    assert "shorter" in rejection.payload["repair"]
    assert rejection.payload["max_output_tokens_plan"] == int(
        task.budgets["max_output_tokens_plan"]
    ), "the operator's actual lever must appear in the audit record"
    # The retry still happens: truncation is not fatal, and a shorter plan fits.
    assert len(tasks.get_steps(database, committed.plan_id)) == 1


async def test_a_revision_that_reproduces_the_plan_is_refused_not_charged(runtime):
    """`max_plan_revisions` budgets repairs, and an unchanged plan is not one.

    `commit_plan(revision=True)` increments `spent["revisions"]` for whatever it
    is handed, without comparing it to the plan version it replaces. A revision
    that re-commits the steps already in force therefore returns the loop to a
    bit-identical state — same steps, same criteria, same unmet evidence — so
    the next iteration decides the same way and the one after that too, and
    every revision the task owns is spent without a single changed plan. The
    task then dies on `max_plan_revisions` having attempted zero repairs, which
    reads in the audit exactly like a model that tried three times and failed.

    Commit is the last point where a repair prompt still exists — the same
    place `P2_EVIDENCE_NEEDS_A_TOOL` catches its own unsatisfiable shape — so
    an unchanged revision belongs there, refused with something to change,
    rather than charged. Refusing it must not cost termination: `plan.produce`
    already fails the task after its second rejected attempt, so a model that
    keeps reproducing the plan still stops, and stops saying why.
    """
    database, _, _ = runtime
    # `scripted` registers the plan as a standing response, so every plan call —
    # the first and each revision — returns the steps the task already holds.
    fake = scripted(repeat={"decision": "revise_plan"})
    task = new_task(
        database, budgets={**AgentSettings().budget_snapshot(), "max_plan_revisions": 2}
    )

    final = await drive(runtime, fake, task.task_id, iterations=12)

    # Stopping is the guarantee, not dying: since 2026-08-09 an unusable
    # revision parks for guidance instead of failing, because steps have run
    # and receipts are earned by then. What must still hold is that the loop
    # stops and says why.
    assert final.status not in {"queued", "planning", "running"}, "it must still stop"
    assert final.status == "waiting_for_user"
    assert final.result and "different angle" in final.result
    assert final.spent["revisions"] == 0, (
        "a revision that reproduces the plan it replaces was charged to the repair budget: "
        f"{final.spent['revisions']} spent, task ended {final.status} with {final.result!r}"
    )
    rejections = [event for event in events.list_events(database) if event.type == "plan_rejected"]
    assert rejections, "the model must be told the revision changed nothing"
    exhausted = [
        event
        for event in events.list_events(database)
        if event.type == "budget_exhausted" and event.payload["budget"] == "max_plan_revisions"
    ]
    assert not exhausted, "the audit must not record a repair budget the task never spent"
