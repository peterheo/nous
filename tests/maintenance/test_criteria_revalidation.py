"""Plan item 3.4: each criterion is validated once, and completed steps stay completed.

``_write_preconditions`` re-ran every earlier step's validators before every
side-effecting action, and the active step's criteria were computed twice per
iteration — O(steps²) validator executions per task, all re-deriving verdicts
the completion gate had already recorded.
"""

from __future__ import annotations

import pytest

from harness.agent import execution as execution_module
from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import db, tasks
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway

PLAN = {
    "steps": [
        {
            "description": "Read the evidence",
            "tools": ["read_file"],
            "completion_criteria": [
                {
                    "text": "The evidence file exists",
                    "verification": "deterministic",
                    "validator": 'file_exists("evidence.txt")',
                }
            ],
        },
        {
            "description": "Write the report",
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

DECISIONS = [
    {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "evidence.txt"}},
    {"decision": "complete_step"},
    {
        "decision": "call_tool",
        "tool_id": "write_file",
        "arguments": {"path": "out.txt", "content": "done"},
    },
    {"decision": "complete_step"},
    {"decision": "finish", "result": "written"},
]


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "evidence.txt").write_text("evidence", encoding="utf-8")
    registry = build_registry(write_file_max_bytes=262144)
    gateway = ToolGateway(database, registry, workspace)

    evaluations: list[str] = []
    real = execution_module.validators.evaluate

    def spy(database, *, task_id, workspace, validator, step_id):
        evaluations.append(step_id)
        return real(
            database, task_id=task_id, workspace=workspace, validator=validator, step_id=step_id
        )

    monkeypatch.setattr(execution_module.validators, "evaluate", spy)
    return database, workspace, registry, gateway, evaluations


async def test_a_completed_step_is_not_revalidated_by_a_later_write(runtime):
    database, workspace, registry, gateway, evaluations = runtime
    fake = FakeLLM()
    fake.queue_structured(PLAN_SCHEMA_NAME, PLAN)
    fake.add_structured_sequence(DECISION_SCHEMA_NAME, DECISIONS)
    task = tasks.create(
        database,
        goal="write out.txt from the evidence file",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )

    per_iteration: list[int] = []
    for _ in range(len(DECISIONS) + 1):
        before = len(evaluations)
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_deadbeef",
        )
        per_iteration.append(len(evaluations) - before)

    # Iteration 3 completes step 1: its one deterministic criterion is checked
    # once, where the instruction and the completion decision used to check it
    # separately.
    assert per_iteration[2] == 1
    # Iteration 4 is the side-effecting write in step 2. Step 1 is completed and
    # its verdict is durable, so nothing is re-validated here.
    assert per_iteration[3] == 0
    assert (
        evaluations.count(
            tasks.get_steps(database, tasks.get(database, task.task_id).plan_id)[0].step_id
        )
        == 1
    )

    assert (workspace / "out.txt").read_text(encoding="utf-8") == "done"
    assert tasks.get(database, task.task_id).status == "completed"
