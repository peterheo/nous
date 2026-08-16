"""Worker concurrency (invariants 5–7).

The worker processes one job at a time today. These tests treat concurrency
as already present, because discovering a claim race after concurrency ships
costs far more than asserting it now.

Assertions throughout: one side effect, no lost job, no permanently claimed
dead job, priority order respected.
"""

from __future__ import annotations

from harness.config import AgentSettings, ContextSettings
from harness.store import events, jobs, tasks
from harness.tools.gateway import ToolGateway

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


async def test_a_task_whose_driving_job_dies_does_not_stay_alive_forever(
    database, tmp_path, fake_llm, monkeypatch
):
    """A dead `agent_step` leaves nobody to advance or end its task.

    `reconcile` already covers the two other ways a task is orphaned — process
    restart, and an in-process retry after a worker died mid-dispatch, whose
    comment in `loop.py` says it exists so a task is not "stranded until the
    next process restart". The third way had no trigger: when the job itself
    dies, `run_and_reschedule` is never called again, so nothing reconciles.
    `task_a86c2e43` (2026-08-06) sat in `planning` for 2h29m after its job
    died at 17:32, until an unrelated deploy restarted the container.
    """
    from harness.jobs.worker import ActivityTracker, Worker
    from harness.tools.builtin import build_registry

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    task = tasks.create(database, goal="Hi Nous", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)

    async def unreachable(*args, **kwargs):
        raise RuntimeError("503 Service Unavailable")

    monkeypatch.setattr("harness.agent.loop.run_and_reschedule", unreachable)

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

    agent_job = next(j for j in jobs.list_all(database) if j.kind == "agent_step")
    assert agent_job.status == "dead", "the test must actually kill the job"
    assert tasks.get(database, task.task_id).status in tasks.TERMINAL_STATUSES, (
        "the task outlived the only thing that could advance it"
    )


async def test_the_configured_retry_backoff_reaches_the_queue(
    database, settings, fake_llm, monkeypatch
):
    """The spacing is worthless if the worker never passes it on.

    `jobs.fail` defaults `retry_backoff_s` to 0 so the store's own tests can
    assert the cap-then-die contract without waiting on a clock. That default
    is exactly how this repair could sit correct in the store and absent in
    production, so the wiring is asserted rather than assumed — along with the
    shipped value actually covering the outage that motivated it.
    """
    from harness.api.services import build_services
    from harness.config import JobSettings

    services = build_services(settings=settings, database=database, llm=fake_llm)

    assert services.worker.retry_backoff_s == settings.jobs.retry_backoff_s

    async def unavailable(*args, **kwargs):
        raise RuntimeError("503 Service Unavailable")

    # Exercise the ordinary-handler branch, not `agent_step`: production
    # extraction jobs were exhausting every configured attempt inside one
    # llama.cpp cold-start window even though the worker held a backoff value.
    monkeypatch.setattr("harness.jobs.handlers.HANDLERS", {"extract": unavailable})
    monkeypatch.setattr("harness.jobs.handlers.HANDLED_KINDS", frozenset({"extract"}))
    job_id = jobs.enqueue(database, kind="extract", payload={})
    services.worker.idle_seconds = 0

    await services.worker.run_once()

    retried = jobs.get(database, job_id)
    assert retried.status == "queued"
    assert retried.run_after is not None, (
        "a configured delay stored only on the worker does not space ordinary job attempts"
    )
    assert jobs.claim_next(database, kinds={"extract"}) is None, (
        "the failed extraction became claimable again inside the same outage"
    )

    shipped = JobSettings()
    span = sum(shipped.retry_backoff_s * 2**n for n in range(shipped.max_attempts - 1))
    assert span >= 32, (
        "attempts must span a llama.cpp cold start, measured at 32s on 2026-08-06; "
        f"this configuration spans {span}s"
    )
