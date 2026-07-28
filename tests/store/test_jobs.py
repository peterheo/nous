"""The job queue: claiming, priority, retry, and death.

Job *races* under concurrency live in ``tests/crash/`` (§20). What is here
is the single-claimant contract the queue offers.
"""

from __future__ import annotations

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
