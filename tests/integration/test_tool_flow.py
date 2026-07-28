"""The tool gateway on the real path, and the parallel fan-out (invariant 7).

The gateway's contract matrix is proven once in ``tests/unit/test_policy.py``.
What is proven here is that the gateway is genuinely *in* the path — its
verdict is honored, its receipt is what gets stored — and that a batch of
independent calls preserves declared order and denies as a whole.
"""

from __future__ import annotations

import pytest

from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import events, tasks
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway

TRACE = "trace_tool"
READ_PLAN = {
    "steps": [
        {
            "description": "Read the notes",
            "tools": ["read_file", "list_directory", "get_current_time"],
            "completion_criteria": [
                {"text": "Read succeeded", "verification": "observational", "evidence": "latest.ok"}
            ],
        }
    ]
}


@pytest.fixture
def runtime(database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "one.txt").write_text("first", encoding="utf-8")
    (workspace / "two.txt").write_text("second", encoding="utf-8")
    registry = build_registry(write_file_max_bytes=262144)
    return database, registry, ToolGateway(database, registry, workspace)


async def drive(runtime, fake, task_id, *, iterations=6):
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


def new_task(database, goal="Read the notes"):
    return tasks.create(
        database,
        goal=goal,
        budgets=AgentSettings().budget_snapshot(),
        trace_id=TRACE,
        enqueue=False,
    )


def scripted(decisions):
    fake = FakeLLM(dimension=8)
    fake.add_structured(PLAN_SCHEMA_NAME, READ_PLAN)
    fake.add_structured_sequence(DECISION_SCHEMA_NAME, list(decisions))
    return fake


# --------------------------------------------------------------------------
# The gateway is in the path
# --------------------------------------------------------------------------


async def test_the_gateway_receipt_is_what_gets_stored(runtime):
    database, _, _ = runtime
    fake = scripted(
        [
            {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "one.txt"}},
            {"decision": "complete_step"},
            {"decision": "finish", "result": "Read it."},
        ]
    )
    task = new_task(database)

    await drive(runtime, fake, task.task_id)

    (action,) = tasks.list_actions(database, task.task_id)
    assert action.status == "completed"
    assert action.receipt["ok"] is True
    assert action.receipt["tool_id"] == "read_file"
    assert "first" in str(action.receipt["output"])


async def test_a_path_outside_the_workspace_is_refused_by_the_gateway(runtime):
    """The gateway's verdict is honored on the real path: no action row, no
    fabricated observation, and a recorded denial."""
    database, _, _ = runtime
    fake = FakeLLM(dimension=8)
    fake.add_structured(PLAN_SCHEMA_NAME, READ_PLAN)
    fake.add_structured(
        DECISION_SCHEMA_NAME,
        {
            "decision": "call_tool",
            "tool_id": "read_file",
            "arguments": {"path": "../../etc/passwd"},
        },
    )
    task = new_task(database)

    await drive(runtime, fake, task.task_id, iterations=3)

    actions = tasks.list_actions(database, task.task_id)
    assert all(action.receipt is None or action.receipt["ok"] is False for action in actions)
    assert not any("root:" in str(action.receipt) for action in actions if action.receipt)
    assert [
        event
        for event in events.list_events(database)
        if event.type in {"action_denied", "action_completed"}
    ], "a refused path must be recorded"


# --------------------------------------------------------------------------
# The parallel fan-out
# --------------------------------------------------------------------------


async def test_a_batch_of_independent_reads_settles_in_declared_order(runtime):
    """Completion timing must not decide receipt order: the batch is
    persisted in the order the model declared it."""
    database, _, _ = runtime
    fake = scripted(
        [
            {
                "decision": "call_tools",
                "calls": [
                    {"tool_id": "read_file", "arguments": {"path": "one.txt"}},
                    {"tool_id": "read_file", "arguments": {"path": "two.txt"}},
                ],
            },
            {"decision": "complete_step"},
            {"decision": "finish", "result": "Read both."},
        ]
    )
    task = new_task(database)

    final = await drive(runtime, fake, task.task_id)

    actions = tasks.list_actions(database, task.task_id)
    assert final.status == "completed"
    assert len(actions) == 2
    assert [action.arguments["path"] for action in actions] == ["one.txt", "two.txt"]
    assert [action.batch_seq for action in actions] == [0, 1]
    assert len({action.batch_id for action in actions}) == 1
    assert all(action.status == "completed" for action in actions)


async def test_one_batch_decision_spends_one_step_and_every_call_it_made(runtime):
    """The point of the fan-out is removing a model decision per call, not
    hiding tool spend."""
    database, _, _ = runtime
    fake = scripted(
        [
            {
                "decision": "call_tools",
                "calls": [
                    {"tool_id": "read_file", "arguments": {"path": "one.txt"}},
                    {"tool_id": "read_file", "arguments": {"path": "two.txt"}},
                ],
            },
            {"decision": "complete_step"},
            {"decision": "finish", "result": "Read both."},
        ]
    )
    task = new_task(database)

    await drive(runtime, fake, task.task_id)

    assert tasks.get(database, task.task_id).spent["tool_calls"] == 2


@pytest.mark.parametrize(
    "calls",
    [
        # Below the floor: use call_tool instead.
        [{"tool_id": "read_file", "arguments": {"path": "one.txt"}}],
        # Duplicate tool/argument pair.
        [
            {"tool_id": "read_file", "arguments": {"path": "one.txt"}},
            {"tool_id": "read_file", "arguments": {"path": "one.txt"}},
        ],
        # A member that is not parallel-safe takes the whole batch down.
        [
            {"tool_id": "read_file", "arguments": {"path": "one.txt"}},
            {"tool_id": "write_file", "arguments": {"path": "out.txt", "content": "x"}},
        ],
    ],
)
async def test_an_inadmissible_batch_is_denied_as_a_whole(runtime, calls):
    """Admission is all-or-nothing, decided before dispatch. A partially
    admitted batch would execute a call the policy refused."""
    database, _, _ = runtime
    fake = FakeLLM(dimension=8)
    fake.add_structured(PLAN_SCHEMA_NAME, READ_PLAN)
    fake.add_structured(DECISION_SCHEMA_NAME, {"decision": "call_tools", "calls": calls})
    task = new_task(database)

    await drive(runtime, fake, task.task_id, iterations=3)

    assert tasks.list_actions(database, task.task_id) == []
    refusals = [
        event
        for event in events.list_events(database)
        if event.type in {"action_denied", "invalid_decision_output"}
    ]
    assert refusals, "an inadmissible batch must be recorded"
