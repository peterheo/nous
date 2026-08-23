"""Shared helpers for the agent-loop integration tests.

Split out of the former ``tests/integration/test_agent_flow.py`` (2026-08-23):
the standing plans and the driving helpers used by every one of
`test_agent_happy_path.py`, `test_agent_grounding.py`,
`test_agent_termination.py`, and `test_agent_resumption.py`. Not collected —
`tests/support/` never is — so each test file imports what it needs by name.
The `runtime` fixture itself lives in `tests/integration/conftest.py` instead,
since a fixture used as a test parameter name collides with itself under
ruff's F811 when it is also an imported name in the same module.

``drive`` has a sibling, inline copy in `tests/evals/scripted.py`, which notes
it should eventually call this one; that consolidation is out of scope here.
"""

from __future__ import annotations

from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import tasks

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
