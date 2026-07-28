"""The crash matrix (invariants 1–4).

One question, asked at every boundary:

> Can this state lead to a duplicate side effect?

For a transactional tool the answer must be no. For a genuinely ambiguous
one the acceptable outcomes are reconcile or ask — never blind replay.

Crashes are injected through the store's own pre-commit hooks, which is
faithful and three orders of magnitude faster than a real process kill.
"""

from __future__ import annotations

import pytest

from harness.agent.recover import reconcile
from harness.config import AgentSettings
from harness.store import events, tasks
from harness.tools.receipts import receipt_envelope
from tests.support.crash import Crash, crash_now

BUDGETS = AgentSettings().budget_snapshot()
TRACE = "trace_crash"
DISCLOSURE = {
    "tool_id": "web_fetch",
    "provider": "firecrawl",
    "host": "api.example.test",
    "data_categories": ["url"],
    "opt_in_source": "config",
}


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "workspace"
    path.mkdir()
    return path


@pytest.fixture
def running(database):
    task = tasks.create(database, goal="Fetch a page", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Fetch", "tools": ["web_fetch"], "completion_criteria": []}],
        trace_id=TRACE,
    )
    return tasks.get(database, task.task_id)


@pytest.fixture
def step_id(database, running):
    return tasks.active_step(database, running.task_id).step_id


def dispatch(database, task_id, step_id, **kwargs):
    kwargs.setdefault("tool_id", "web_fetch")
    kwargs.setdefault("arguments", {"url": "https://example.test/a"})
    kwargs.setdefault("idempotency_key", "idem_one")
    return tasks.dispatch_action(
        database, task_id=task_id, step_id=step_id, trace_id=TRACE, **kwargs
    )


def side_effects(database, task_id):
    """Actions that actually reached the provider, by receipt."""
    return [
        action
        for action in tasks.list_actions(database, task_id)
        if action.receipt is not None and action.receipt.get("ok")
    ]


# --------------------------------------------------------------------------
# Before the intent is committed
# --------------------------------------------------------------------------


def test_a_crash_before_the_intent_commits_leaves_nothing_to_replay(database, running, step_id):
    """The action row, the external-call disclosure, the spend, and the
    pending pointer all commit together — or none of them do."""
    with pytest.raises(Crash):
        tasks.dispatch_action(
            database,
            task_id=running.task_id,
            step_id=step_id,
            tool_id="web_fetch",
            arguments={"url": "https://example.test/a"},
            idempotency_key="idem_one",
            trace_id=TRACE,
            external_disclosure=dict(DISCLOSURE),
            prior_state_loader=lambda: crash_now(None),
        )

    task = tasks.get(database, running.task_id)
    assert tasks.list_actions(database, running.task_id) == []
    assert task.pending_action_id is None
    assert task.spent["tool_calls"] == 0
    assert not [e for e in events.list_events(database) if e.type == "external_call_recorded"]


def test_the_same_key_after_a_failed_dispatch_still_produces_one_action(database, running, step_id):
    """The retry is the first successful dispatch, not a second one."""
    with pytest.raises(Crash):
        tasks.dispatch_action(
            database,
            task_id=running.task_id,
            step_id=step_id,
            tool_id="web_fetch",
            arguments={"url": "https://example.test/a"},
            idempotency_key="idem_one",
            trace_id=TRACE,
            prior_state_loader=lambda: crash_now(None),
        )

    retried = dispatch(database, running.task_id, step_id)

    assert len(tasks.list_actions(database, running.task_id)) == 1
    assert retried.status == "pending"


# --------------------------------------------------------------------------
# After the intent, around the send
# --------------------------------------------------------------------------


def test_a_dispatched_but_unsettled_action_is_exactly_the_interrupted_state(
    database, running, step_id
):
    """Dying anywhere between dispatch and receipt persistence leaves one
    shape on disk: the action pending, the pointer set, no receipt. That is
    what recovery has to recognize, so it is asserted directly rather than
    inferred from a mocked seam."""
    action = dispatch(database, running.task_id, step_id)

    stored = tasks.get_action(database, action.action_id)
    assert stored.status == "pending"
    assert stored.receipt is None
    assert tasks.get(database, running.task_id).pending_action_id == action.action_id
    assert side_effects(database, running.task_id) == []


def test_recovery_settles_an_interrupted_action_once_and_never_re_issues_it(
    database, running, step_id, workspace
):
    """Restart recovery is idempotent: running it twice must not produce a
    second receipt, a second action, or a second side effect."""
    action = dispatch(database, running.task_id, step_id)

    reconcile(database, workspace=workspace, task_id=running.task_id, enqueue=False)
    first = tasks.get_action(database, action.action_id)
    reconcile(database, workspace=workspace, task_id=running.task_id, enqueue=False)
    second = tasks.get_action(database, action.action_id)

    assert first.status == second.status
    assert first.receipt == second.receipt
    assert len(tasks.list_actions(database, running.task_id)) == 1
    assert len(side_effects(database, running.task_id)) <= 1


def test_after_the_receipt_persists_a_replay_changes_nothing(database, running, step_id):
    action = dispatch(database, running.task_id, step_id)
    tasks.complete_action(
        database,
        action.action_id,
        receipt=receipt_envelope(tool_id="web_fetch", ok=True, output={"status": 200}),
        ok=True,
        trace_id=TRACE,
    )

    replayed = tasks.complete_action(
        database,
        action.action_id,
        receipt=receipt_envelope(tool_id="web_fetch", ok=True, output={"status": 500}),
        ok=True,
        trace_id=TRACE,
    )

    assert replayed.receipt["output"] == {"status": 200}
    assert len([e for e in events.list_events(database) if e.type == "action_completed"]) == 1


# --------------------------------------------------------------------------
# Ambiguity is never resolved by replay
# --------------------------------------------------------------------------


def test_an_unverifiable_send_that_may_have_happened_asks_rather_than_retries(
    database, running, step_id
):
    action = dispatch(database, running.task_id, step_id, requires_confirmation=True)
    tasks.confirm_action(database, running.task_id, action.action_id, trace_id=TRACE)
    tasks.record_send_attempt(database, action.action_id, trace_id=TRACE)

    parked = tasks.route_external_ambiguity(database, action.action_id, trace_id=TRACE)

    assert parked.status == "waiting_for_user"
    assert "will not retry automatically" in parked.result
    assert len(side_effects(database, running.task_id)) == 0


def test_a_confirmation_request_survives_restart_untouched(database, running, step_id, workspace):
    """A durable human decision must not be resolved by a machine while
    nobody was looking."""
    action = dispatch(database, running.task_id, step_id, requires_confirmation=True)

    reconcile(database, workspace=workspace, enqueue=False)

    assert tasks.get_action(database, action.action_id).status == "pending"
    assert tasks.get_action(database, action.action_id).confirmed_at is None
    assert tasks.get(database, running.task_id).status == "waiting_for_user"
    decisions = [
        event.payload["decision"]
        for event in events.list_events(database)
        if event.type == "task_reconciled"
    ]
    assert decisions == ["awaiting_confirmation"]


def test_a_task_past_its_deadline_is_expired_at_restart(database, workspace):
    """§6.1: a boundary reaches any non-terminal task."""
    task = tasks.create(
        database, goal="Old work", budgets={**BUDGETS, "task_deadline_s": 1}, trace_id=TRACE
    )
    with database.connect() as connection:
        connection.execute(
            "UPDATE tasks SET deadline_at = '2020-01-01T00:00:00Z' WHERE task_id = ?",
            (task.task_id,),
        )

    reconcile(database, workspace=workspace, enqueue=False)

    assert tasks.get(database, task.task_id).status == "expired"


def test_a_terminal_task_is_left_alone_by_recovery(database, workspace):
    task = tasks.create(database, goal="Finished", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "cancelled", trace_id=TRACE)
    before = tasks.get(database, task.task_id).version

    reconcile(database, workspace=workspace, enqueue=False)

    assert tasks.get(database, task.task_id).version == before
