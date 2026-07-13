from __future__ import annotations

from harness.agent import recover
from harness.config import AgentSettings
from harness.store import db, tasks


def _running_task(database):
    task = tasks.create(
        database,
        goal="recover",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_deadbeef")
    tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "Read",
                "tools": ["read_file"],
                "completion_criteria": [
                    {
                        "text": "Read succeeded",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            }
        ],
        trace_id="trace_deadbeef",
    )
    return tasks.get(database, task.task_id)


def test_pending_read_is_failed_for_a_new_attempt_after_restart(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    task = _running_task(database)
    step = tasks.active_step(database, task.task_id)
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="read_file",
        arguments={"path": "note.txt"},
        idempotency_key=f"{task.task_id}:1:1:1",
        trace_id="trace_deadbeef",
    )
    recover.reconcile(database, workspace=workspace)
    assert tasks.get_action(database, action.action_id).status == "failed"
    assert tasks.get(database, task.task_id).status == "running"
    assert tasks.action_attempt(database, task.task_id, step.step_id) == 2


def test_waiting_for_user_survives_restart_untouched(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    task = _running_task(database)
    waiting = tasks.transition(
        database,
        task.task_id,
        "waiting_for_user",
        trace_id="trace_deadbeef",
        result="Which format?",
        checkpoint_reason="waiting_for_user",
    )
    recover.reconcile(database, workspace=workspace)
    recovered = tasks.get(database, task.task_id)
    assert recovered.status == "waiting_for_user"
    assert recovered.result == "Which format?"
    assert recovered.checkpoint_id == waiting.checkpoint_id
