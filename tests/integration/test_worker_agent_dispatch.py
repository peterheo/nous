"""The worker must be able to actually call the agent loop.

Invariant 4 says the agent loop terminates every task in a legal state with a
recorded reason. That presumes the worker can reach the loop at all — and on
2026-08-17 it could not. `jobs/worker.py` passed `code_settings=` to
`agent/loop.py:run_and_reschedule`, whose signature never gained the parameter
when M50-M53 threaded it through `run_iteration`. Every `agent_step` job raised
`TypeError` on entry: 15 `job_failed` and 5 `job_dead` in one 30-minute window
on peter-sys, tasks expiring with `steps: 0`, and the hourly scheduled mail
check dead since commit 6d74f24.

Nothing caught it because every existing test of this path monkeypatches
`run_and_reschedule` with a `*args, **kwargs` stub — which is exactly the
contract the fault lived in. `tests/CLAUDE.md` says to mock what we do not own
and lists the worker as real, always; a `**kwargs` stand-in for our own facade
erases the call it is standing in for. So this test fakes only the model.

Config-independent by construction: the worker passes the keyword whether or not
Phase 13 is enabled, so `[code].enabled = false` and a zeroed `CodeSettings`
still fail. The default `Worker` below carries no code settings at all.
"""

from __future__ import annotations

import pytest

from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.store import events, jobs, tasks
from harness.tools.gateway import ToolGateway

BUDGETS = AgentSettings().budget_snapshot()
TRACE = "trace_worker_agent_dispatch"

PLAN = {
    "steps": [
        {
            "description": "Greet the operator",
            "tools": ["get_current_time"],
            "completion_criteria": [
                {"text": "Greeted", "verification": "observational", "evidence": "latest.ok"}
            ],
        }
    ]
}

pytestmark = pytest.mark.asyncio


async def test_the_worker_can_invoke_the_agent_loop(database, tmp_path, fake_llm):
    """A queued `agent_step` must not die on the call itself.

    The assertion is deliberately about the *call*, not about what the iteration
    decided: any TypeError naming an unexpected keyword means the worker and the
    loop facade disagree about their interface, whatever the model did next.
    """
    from harness.jobs.worker import ActivityTracker, Worker
    from harness.tools.builtin import build_registry

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    task = tasks.create(database, goal="Say hello", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)

    # Scripted so the iteration runs to a real conclusion rather than dying on an
    # unscripted call: an interface fault would otherwise be indistinguishable
    # from a missing canned response.
    fake_llm.add_structured(PLAN_SCHEMA_NAME, PLAN)
    fake_llm.add_structured(DECISION_SCHEMA_NAME, {"decision": "complete", "message": "Hello."})

    worker = Worker(
        database,
        fake_llm,
        activity=ActivityTracker(),
        idle_seconds=0,
        max_attempts=1,
        agent_registry=registry,
        agent_gateway=ToolGateway(database, registry, workspace),
        context_settings=ContextSettings(),
        workspace=workspace,
    )
    await worker.run_once()

    signature_faults = [
        row
        for row in events.list_by_types(database, ("job_failed", "job_dead"))
        if "unexpected keyword argument" in str(row.payload)
    ]
    assert not signature_faults, (
        "the worker and run_and_reschedule disagree about their interface: "
        f"{[str(row.payload) for row in signature_faults]}"
    )

    agent_job = next(j for j in jobs.list_all(database) if j.kind == "agent_step")
    failures = [
        str(row.payload) for row in events.list_by_types(database, ("job_failed", "job_dead"))
    ]
    assert agent_job.status != "dead", (
        f"the agent_step job died on its first attempt, so nothing can advance the task: {failures}"
    )
