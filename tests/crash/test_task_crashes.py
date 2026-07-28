"""Restart recovery decides each interrupted action by what it can observe.

The `write_file` branch is the sharpest case in the system: the file either
carries the intended content or it does not, and that observation — not a
guess — decides whether the action completed. Getting this wrong means
either losing a write that happened or repeating one that did.
"""

from __future__ import annotations

import pytest

from harness.agent.recover import reconcile
from harness.config import AgentSettings
from harness.store import events, tasks
from harness.tools.builtin import build_registry

BUDGETS = AgentSettings().budget_snapshot()
TRACE = "trace_write_crash"
CONTENT = "the intended content\n"


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "workspace"
    path.mkdir()
    return path


@pytest.fixture
def registry():
    return build_registry(write_file_max_bytes=262144)


def running_task(database, tool="write_file"):
    task = tasks.create(database, goal="Write a note", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Write", "tools": [tool], "completion_criteria": []}],
        trace_id=TRACE,
    )
    return tasks.get(database, task.task_id)


def dispatch_write(database, task, **kwargs):
    step_id = tasks.active_step(database, task.task_id).step_id
    arguments = {"path": "note.txt", "content": CONTENT}
    return tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step_id,
        tool_id="write_file",
        arguments=arguments,
        idempotency_key="idem_write",
        intent_hash=tasks.content_hash(CONTENT),
        trace_id=TRACE,
        **kwargs,
    )


def decisions(database):
    return [
        event.payload["decision"]
        for event in events.list_events(database)
        if event.type == "task_reconciled"
    ]


def test_a_write_whose_effect_landed_is_completed_from_the_intent_hash(
    database, workspace, registry
):
    """The file matches what was intended, so the write happened. Recording
    it as failed would make the next attempt write it twice."""
    task = running_task(database)
    action = dispatch_write(database, task)
    (workspace / "note.txt").write_text(CONTENT, encoding="utf-8")

    reconcile(database, workspace=workspace, registry=registry, enqueue=False)

    settled = tasks.get_action(database, action.action_id)
    assert settled.status == "completed"
    assert settled.receipt["ok"] is True
    assert settled.receipt["output"]["reconciled"] is True
    assert decisions(database) == ["write_completed_from_intent_hash"]


def test_a_write_whose_effect_never_landed_fails_so_it_can_be_retried(
    database, workspace, registry
):
    task = running_task(database)
    action = dispatch_write(database, task)
    # No file on disk: the process died before the effect.

    reconcile(database, workspace=workspace, registry=registry, enqueue=False)

    settled = tasks.get_action(database, action.action_id)
    assert settled.status == "failed"
    assert settled.receipt["error"] == "interrupted_before_effect"
    assert decisions(database) == ["write_failed_no_matching_effect"]


def test_a_file_with_different_content_is_not_mistaken_for_the_write(database, workspace, registry):
    """Someone else's file at the same path is not evidence that this write
    completed."""
    task = running_task(database)
    action = dispatch_write(database, task)
    (workspace / "note.txt").write_text("something else entirely", encoding="utf-8")

    reconcile(database, workspace=workspace, registry=registry, enqueue=False)

    assert tasks.get_action(database, action.action_id).status == "failed"
    assert (workspace / "note.txt").read_text(encoding="utf-8") == "something else entirely"


def test_an_interrupted_read_fails_so_the_task_can_retry_it(database, workspace, registry):
    """A read has no side effect, so failing it costs nothing and lets the
    task try again rather than stranding it."""
    task = running_task(database, tool="read_file")
    step_id = tasks.active_step(database, task.task_id).step_id
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step_id,
        tool_id="read_file",
        arguments={"path": "note.txt"},
        idempotency_key="idem_read",
        trace_id=TRACE,
    )

    reconcile(database, workspace=workspace, registry=registry, enqueue=False)

    settled = tasks.get_action(database, action.action_id)
    assert settled.status == "failed"
    assert settled.receipt["error"] == "interrupted"
    assert decisions(database) == ["read_action_failed_for_retry"]
    assert tasks.get(database, task.task_id).pending_action_id is None


def test_recovery_is_idempotent_across_repeated_restarts(database, workspace, registry):
    """A crash loop must not accumulate receipts or re-decide a settled
    action."""
    task = running_task(database)
    action = dispatch_write(database, task)
    (workspace / "note.txt").write_text(CONTENT, encoding="utf-8")

    reconcile(database, workspace=workspace, registry=registry, enqueue=False)
    first = tasks.get_action(database, action.action_id)
    reconcile(database, workspace=workspace, registry=registry, enqueue=False)

    assert tasks.get_action(database, action.action_id) == first
    assert len([e for e in events.list_events(database) if e.type == "action_completed"]) == 1
    # The second pass sees nothing pending and records `unchanged`; the write
    # decision itself is taken exactly once.
    assert decisions(database).count("write_completed_from_intent_hash") == 1


def test_an_interrupted_parallel_batch_fails_atomically_so_it_can_be_retried(
    database, workspace, registry
):
    """A half-settled batch would let a retry re-run only some members.
    Recovery fails every member together."""
    task = running_task(database, tool="read_file")
    step_id = tasks.active_step(database, task.task_id).step_id
    tasks.dispatch_action_batch(
        database,
        task_id=task.task_id,
        step_id=step_id,
        calls=[
            {
                "tool_id": "read_file",
                "arguments": {"path": "one.txt"},
                "idempotency_key": "k1",
                "external_disclosure": None,
            },
            {
                "tool_id": "read_file",
                "arguments": {"path": "two.txt"},
                "idempotency_key": "k2",
                "external_disclosure": None,
            },
        ],
        trace_id=TRACE,
    )

    reconcile(database, workspace=workspace, registry=registry, enqueue=False)

    actions = tasks.list_actions(database, task.task_id)
    assert len(actions) == 2
    assert {action.status for action in actions} == {"failed"}
    assert decisions(database) == ["parallel_read_batch_failed_for_retry"]
    assert tasks.get(database, task.task_id).pending_action_id is None
