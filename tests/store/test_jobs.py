"""The job queue: claiming, priority, retry, and death.

Job *races* under concurrency live in ``tests/crash/`` (§20). What is here
is the single-claimant contract the queue offers.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from harness.store import events, jobs

ALL_KINDS = {"agent_step", "extract", "embed", "consolidate", "summarize"}


def test_a_claim_takes_one_job_and_a_second_claimant_gets_nothing(database):
    job_id = jobs.enqueue(database, kind="extract", payload={})

    first = jobs.claim_next(database, kinds=ALL_KINDS)
    second = jobs.claim_next(database, kinds=ALL_KINDS)

    assert (first.job_id, first.status, first.attempts) == (job_id, "running", 1)
    assert second is None
    assert jobs.status_counts(database)["running"] == 1


def test_claim_order_is_priority_then_arrival_and_respects_deferral(database):
    """An agent step must not queue behind a maintenance backlog, and a
    deferred job is invisible until its time."""
    jobs.enqueue(database, kind="embed", payload={}, priority=2)
    urgent = jobs.enqueue(database, kind="agent_step", payload={}, priority=1)
    jobs.enqueue(database, kind="agent_step", payload={}, run_after="2099-01-01T00:00:00Z")

    assert jobs.claim_next(database, kinds=ALL_KINDS).job_id == urgent
    jobs.complete(database, urgent)
    assert jobs.claim_next(database, kinds=ALL_KINDS).kind == "embed"
    assert jobs.claim_next(database, kinds=ALL_KINDS) is None


def test_a_job_left_running_by_a_dead_worker_is_recovered_at_startup(database):
    job_id = jobs.enqueue(database, kind="extract", payload={})
    jobs.claim_next(database, kinds=ALL_KINDS)
    # The process dies here: the row stays `running` with nobody working it.

    assert jobs.requeue_running(database) == 1
    assert jobs.get(database, job_id).status == "queued"
    assert jobs.claim_next(database, kinds=ALL_KINDS).job_id == job_id


def test_release_returns_an_interrupted_job_without_burning_an_attempt(database):
    """Interruption is not failure. A shut-down job must not be one strike
    closer to dead."""
    job_id = jobs.enqueue(database, kind="extract", payload={})
    claimed = jobs.claim_next(database, kinds=ALL_KINDS)

    jobs.release(database, job_id)

    released = jobs.get(database, job_id)
    assert released.status == "queued"
    assert released.attempts == claimed.attempts - 1


def test_failure_retries_to_the_cap_then_dies_and_stops_consuming_the_worker(database, trace_id):
    jobs.enqueue(database, kind="extract", payload={})
    for _ in range(2):
        claimed = jobs.claim_next(database, kinds=ALL_KINDS)
        jobs.fail(
            database,
            claimed,
            max_attempts=2,
            trace_id=trace_id,
            session_id=None,
            error={"error_type": "TimeoutError", "error": "upstream did not respond"},
        )

    assert jobs.get(database, claimed.job_id).status == "dead"
    assert jobs.claim_next(database, kinds=ALL_KINDS) is None
    assert [e.type for e in events.list_events(database)] == ["job_failed", "job_dead"]
    assert events.list_events(database)[0].payload["error_type"] == "TimeoutError"

    requeued = jobs.requeue(database, claimed.job_id)
    assert (requeued.status, requeued.attempts) == ("queued", 0)
    with pytest.raises(LookupError):
        jobs.requeue(database, "job_missing")


def test_a_retry_is_deferred_so_attempts_do_not_share_one_outage(database, trace_id):
    """Both attempts landing inside the same outage makes any blip fatal.

    `task_a86c2e43` (2026-08-06) was submitted 20s into a llama.cpp cold
    start, which takes 32s to begin serving. `fail` re-queued with no
    `run_after`, so the retry landed on the next 250ms poll, both attempts
    were spent on 503 inside the same load window, and the job died 1.5s
    after the task was created. Spacing is what makes the retry a second
    chance rather than a second copy of the first.
    """
    jobs.enqueue(database, kind="agent_step", payload={})
    claimed = jobs.claim_next(database, kinds=ALL_KINDS)
    deferrals = []

    for attempt in (1, 2, 3):
        jobs.fail(
            database,
            replace(claimed, attempts=attempt),
            max_attempts=4,
            trace_id=trace_id,
            session_id=None,
            retry_backoff_s=8.0,
            error={"error_type": "HTTPStatusError", "error": "503 Service Unavailable"},
        )
        retried = jobs.get(database, claimed.job_id)
        assert retried.status == "queued"
        deferrals.append(retried.run_after)
        assert jobs.claim_next(database, kinds=ALL_KINDS) is None, "claimable before its time"

    assert deferrals == sorted(deferrals), "each attempt must wait at least as long as the last"
    assert len(set(deferrals)) == 3, "the delay must grow, not repeat"


def test_a_dead_job_is_not_deferred(database, trace_id):
    """Nothing will claim it again, so a `run_after` would only mislead the
    operator reading the queue."""
    jobs.enqueue(database, kind="agent_step", payload={})
    claimed = jobs.claim_next(database, kinds=ALL_KINDS)

    jobs.fail(
        database,
        replace(claimed, attempts=2),
        max_attempts=2,
        trace_id=trace_id,
        session_id=None,
        retry_backoff_s=8.0,
        error={"error_type": "HTTPStatusError", "error": "503 Service Unavailable"},
    )

    dead = jobs.get(database, claimed.job_id)
    assert (dead.status, dead.run_after) == ("dead", None)


def test_a_dead_job_for_a_closed_task_needs_no_attention_and_can_be_dropped(database, trace_id):
    """`/health` must not report a condition nobody can clear.

    `requeue` was the only remedy the queue offered, and requeuing an
    `agent_step` for a task the state machine has already closed does no work.
    Three such rows from 2026-08-01 and 2026-08-06 held `status: degraded` for
    159 consecutive container healthchecks, long enough that the signal stopped
    telling the operator anything about a *new* fault.
    """
    from harness.config import AgentSettings
    from harness.store import tasks

    budgets = AgentSettings().budget_snapshot()
    closed = tasks.create(
        database, goal="done with", budgets=budgets, trace_id=trace_id, enqueue=False
    )
    tasks.force_expire(database, closed.task_id, trace_id=trace_id, result="expired")
    live = tasks.create(
        database, goal="still open", budgets=budgets, trace_id=trace_id, enqueue=False
    )

    def kill(kind, payload):
        jobs.enqueue(database, kind=kind, payload=payload)
        claimed = jobs.claim_next(database, kinds=ALL_KINDS)
        jobs.fail(
            database,
            claimed,
            max_attempts=1,
            trace_id=trace_id,
            session_id=None,
            error={"error_type": "RuntimeError", "error": "boom"},
        )
        return claimed.job_id

    orphan = kill("agent_step", {"task_id": closed.task_id})
    kill("agent_step", {"task_id": live.task_id})
    kill("consolidate", {})
    # `extract` outlives its task: a dead one means the turn's memories were
    # never written, and requeuing it still does that work. Keying the exemption
    # on the terminal task alone reported two such rows as healthy on
    # 2026-08-15, after llama-gen was restarted mid-extraction.
    kill("extract", {"task_id": closed.task_id})

    assert jobs.status_counts(database)["dead"] == 4
    # Only the closed task's `agent_step` is excused. A live task's iteration, a
    # task-less job, and any non-agent_step work still need a human.
    assert jobs.dead_needing_attention(database) == 3

    jobs.discard(database, orphan)
    assert jobs.status_counts(database)["dead"] == 3
    assert jobs.get(database, orphan) is None

    queued = jobs.enqueue(database, kind="extract", payload={})
    with pytest.raises(ValueError):
        jobs.discard(database, queued)
