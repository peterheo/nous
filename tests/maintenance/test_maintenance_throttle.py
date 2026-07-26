"""Plan item 3.1: the maintenance scan is rate-limited and no longer N+1."""

from __future__ import annotations

from harness.jobs import worker as worker_module
from harness.jobs.worker import ActivityTracker, Worker
from harness.llm.fake import FakeLLM
from harness.store import jobs, sessions
from harness.store.db import transaction


def _worker(database, *, interval: float) -> Worker:
    return Worker(
        database,
        FakeLLM(dimension=8),
        activity=ActivityTracker(),
        idle_seconds=0,
        max_attempts=2,
        embedding_dimension=8,
        recent_turn_budget=100,
        consolidation_trigger_sessions=3,
        maintenance_interval_s=interval,
    )


def _spy(monkeypatch) -> list[int]:
    scans: list[int] = []
    real = worker_module.jobs.schedule_maintenance

    def counted(database, **kwargs):
        scans.append(1)
        return real(database, **kwargs)

    monkeypatch.setattr(worker_module.jobs, "schedule_maintenance", counted)
    return scans


async def test_a_second_poll_inside_the_interval_scans_nothing(database, monkeypatch):
    scans = _spy(monkeypatch)
    worker = _worker(database, interval=30.0)

    for _ in range(4):
        await worker.run_once()

    assert len(scans) == 1, "the scan holds a write lock; four poll ticks must not run four scans"


async def test_the_scan_runs_again_once_the_interval_has_passed(database, monkeypatch):
    scans = _spy(monkeypatch)
    worker = _worker(database, interval=30.0)
    # Far ahead of the real monotonic clock, so the P2 idle gate stays open.
    clock = {"now": 1e9}
    monkeypatch.setattr(worker_module.time, "monotonic", lambda: clock["now"])

    await worker.run_once()
    clock["now"] += 29.0
    await worker.run_once()
    clock["now"] += 2.0
    await worker.run_once()

    assert len(scans) == 2


async def test_a_zero_interval_keeps_the_previous_every_tick_behaviour(database, monkeypatch):
    scans = _spy(monkeypatch)
    worker = _worker(database, interval=0.0)

    for _ in range(3):
        await worker.run_once()

    assert len(scans) == 3


def _turns(database, session_id: str, *, count: int, tokens: int, start: int = 1) -> None:
    with transaction(database) as connection:
        for offset in range(count):
            connection.execute(
                "INSERT INTO turns (turn_id, session_id, seq, role, content, token_estimate, "
                "created_at) VALUES (?, ?, ?, 'user', 'x', ?, '2026-07-01T00:00:00Z')",
                (f"turn_{session_id}_{start + offset}", session_id, start + offset, tokens),
            )


def test_only_sessions_past_their_summary_are_scheduled(database):
    """The grouped query must pick exactly what the per-session loop picked."""
    due = sessions.create(database).session_id
    under_budget = sessions.create(database).session_id
    already_covered = sessions.create(database).session_id
    _turns(database, due, count=3, tokens=60)
    _turns(database, under_budget, count=1, tokens=60)
    _turns(database, already_covered, count=3, tokens=60)
    with transaction(database) as connection:
        connection.execute(
            "INSERT INTO summaries (summary_id, session_id, content, covers_seq_start, "
            "covers_seq_end, created_at) "
            "VALUES ('sum_1', ?, 'covered', 1, 3, '2026-07-01T00:00:00Z')",
            (already_covered,),
        )

    scheduled = jobs.schedule_maintenance(
        database, recent_turn_budget=100, consolidation_trigger_sessions=99
    )

    assert scheduled == 1
    assert [job.payload["session_id"] for job in jobs.list_all(database)] == [due]


def test_old_completed_jobs_are_pruned_but_latest_consolidation_state_is_kept(database):
    with transaction(database) as connection:
        for job_id, kind in (("job_old", "extract"), ("job_consolidate", "consolidate")):
            connection.execute(
                "INSERT INTO jobs(job_id, kind, status, created_at, updated_at) "
                "VALUES (?, ?, 'done', '2020-01-01T00:00:00Z', '2020-01-01T00:00:00Z')",
                (job_id, kind),
            )

    assert jobs.prune_completed(database, older_than_days=1) == 1
    assert jobs.get(database, "job_old") is None
    assert jobs.get(database, "job_consolidate") is not None
