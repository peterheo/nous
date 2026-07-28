"""Worker concurrency (invariants 5–7).

The worker processes one job at a time today. These tests treat concurrency
as already present, because discovering a claim race after concurrency ships
costs far more than asserting it now.

Assertions throughout: one side effect, no lost job, no permanently claimed
dead job, priority order respected.
"""

from __future__ import annotations

from harness.config import AgentSettings
from harness.store import events, jobs, tasks

BUDGETS = AgentSettings().budget_snapshot()
TRACE = "trace_race"
ALL_KINDS = {"agent_step", "extract", "embed", "consolidate", "summarize"}


def test_two_workers_racing_one_job_produce_one_claim(database):
    """Both call `claim_next` against the same queue. Exactly one wins, and
    the loser gets nothing rather than a copy."""
    job_id = jobs.enqueue(database, kind="extract", payload={})

    first = jobs.claim_next(database, kinds=ALL_KINDS)
    second = jobs.claim_next(database, kinds=ALL_KINDS)

    assert (first.job_id, first.attempts) == (job_id, 1)
    assert second is None
    assert jobs.status_counts(database)["running"] == 1


def test_a_worker_that_dies_after_claiming_does_not_strand_its_job(database):
    """The row stays `running` with nobody working it. Startup recovery must
    return it to the queue — otherwise a crash quietly loses work."""
    job_id = jobs.enqueue(database, kind="agent_step", payload={})
    jobs.claim_next(database, kinds=ALL_KINDS)

    recovered = jobs.requeue_running(database)

    assert recovered == 1
    assert jobs.get(database, job_id).status == "queued"
    assert jobs.claim_next(database, kinds=ALL_KINDS).job_id == job_id


def test_recovery_does_not_disturb_jobs_that_were_not_running(database):
    jobs.enqueue(database, kind="extract", payload={})

    assert jobs.requeue_running(database) == 0
    assert jobs.status_counts(database)["queued"] == 1


def test_a_cancel_arriving_during_execution_discards_the_result(database):
    """The tool is not killed mid-flight. Its completion boundary sees the
    cancellation and drops the receipt rather than storing a result for a
    task nobody is waiting on."""
    task = tasks.create(database, goal="Fetch", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Fetch", "tools": ["web_fetch"], "completion_criteria": []}],
        trace_id=TRACE,
    )
    step_id = tasks.active_step(database, task.task_id).step_id
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step_id,
        tool_id="web_fetch",
        arguments={"url": "https://example.test/a"},
        idempotency_key="idem_race",
        trace_id=TRACE,
    )

    tasks.cancel(database, task.task_id, trace_id=TRACE)
    settled = tasks.complete_action(
        database, action.action_id, receipt={"leaked": True}, ok=True, trace_id=TRACE
    )

    assert settled.status == "cancelled"
    assert settled.receipt is None
    assert tasks.get(database, task.task_id).status == "cancelled"


def test_a_priority_job_is_served_before_a_backlog(database):
    """An agent step must not wait behind a queue of maintenance work."""
    for _ in range(3):
        jobs.enqueue(database, kind="embed", payload={}, priority=2)
    urgent = jobs.enqueue(database, kind="agent_step", payload={}, priority=1)

    assert jobs.claim_next(database, kinds=ALL_KINDS).job_id == urgent


def test_a_job_that_can_never_succeed_stops_consuming_the_worker(database, trace_id):
    """Without a death condition, one poisoned job starves every other."""
    jobs.enqueue(database, kind="extract", payload={})
    for _ in range(2):
        claimed = jobs.claim_next(database, kinds=ALL_KINDS)
        jobs.fail(database, claimed, max_attempts=2, trace_id=trace_id, session_id=None)

    assert jobs.get(database, claimed.job_id).status == "dead"
    assert jobs.claim_next(database, kinds=ALL_KINDS) is None
    assert [e.type for e in events.list_events(database)] == ["job_failed", "job_dead"]

    requeued = jobs.requeue(database, claimed.job_id)
    assert (requeued.status, requeued.attempts) == ("queued", 0)


def test_an_interrupted_job_is_released_without_a_strike(database):
    """Shutdown is not failure. Charging an attempt for it would push a
    healthy job toward death across a few restarts."""
    job_id = jobs.enqueue(database, kind="extract", payload={})
    claimed = jobs.claim_next(database, kinds=ALL_KINDS)

    jobs.release(database, job_id)

    released = jobs.get(database, job_id)
    assert released.status == "queued"
    assert released.attempts == claimed.attempts - 1
