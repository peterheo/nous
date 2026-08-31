"""The agent loop's happy path (invariant 4).

Driven by scripted fake-model decisions against a real store, real registry,
and real gateway. What is asserted is the machine's shape — the task's
terminal state, the actions and observations recorded, the events
persisted — not the model's wording.

Split out of `test_agent_flow.py` on 2026-08-23 (§T2): this file owns the
uncontested read-only completion and the two prompt-shape guarantees the
planning and decision calls make on it.
"""

from __future__ import annotations

from harness.agent.schema import DECISION_SCHEMA_NAME, EXECUTION_CONTRACT, PLAN_SCHEMA_NAME
from harness.store import events, tasks
from tests.support.agent_flow import drive, new_task, scripted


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
    assert "[WORKING MEMORY] blocks" in EXECUTION_CONTRACT
    assert "Leave it unset otherwise." in EXECUTION_CONTRACT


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
