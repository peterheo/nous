"""Plan items 2.3 and 2.4: health that reflects reality, and a surface for dead jobs."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.cli.jobs import execute
from harness.config import EmbeddingSettings, Settings, WorkspaceSettings
from harness.llm.fake import FakeLLM
from harness.store import events, jobs
from harness.store.db import transaction


@pytest.fixture
def app(tmp_path, database):
    settings = Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        embeddings=EmbeddingSettings(dimension=8),
    )
    return create_app(settings=settings, database=database, llm=FakeLLM(8))


@pytest.fixture
def client(app):
    with TestClient(app) as client:
        yield client


def test_health_reports_a_live_worker_and_an_empty_queue(client):
    body = client.get("/health").json()

    assert body["status"] == "ok"
    assert body["worker"]["alive"] is True
    assert body["worker"]["crash_count"] == 0
    assert body["worker"]["seconds_since_last_iteration"] < 60
    assert body["jobs"] == {"queued": 0, "running": 0, "dead": 0}


def test_a_dead_job_degrades_health(client, database):
    jobs.enqueue(database, kind="extract", payload={})
    (job,) = jobs.list_all(database)
    with transaction(database) as connection:
        connection.execute("UPDATE jobs SET status = 'dead' WHERE job_id = ?", (job.job_id,))

    body = client.get("/health").json()

    assert body["status"] == "degraded"
    assert body["jobs"]["dead"] == 1


def test_a_stopped_worker_degrades_health(client, app):
    app.state.worker_task.cancel()

    body = client.get("/health").json()

    assert body["status"] == "degraded"
    assert body["worker"]["alive"] is False


def test_a_stalled_worker_degrades_health(client, app, monkeypatch):
    import harness.api.routers.health as health_module

    monkeypatch.setattr(health_module, "WORKER_STALL_SECONDS", -1.0)

    body = client.get("/health").json()

    assert body["status"] == "degraded"
    assert body["worker"]["alive"] is True


def test_health_stays_offline_safe(client):
    """No probe of the generation or embedding server: the fake made no calls."""
    assert "llm" not in client.get("/health").json()


def _dead_job(database) -> str:
    jobs.enqueue(database, kind="embed", payload={"memory_id": "mem_1"})
    (job,) = jobs.list_all(database)
    jobs.fail(
        database,
        job,
        max_attempts=0,
        trace_id="trace_test",
        session_id=None,
        error={"error_type": "RuntimeError", "error_detail": "embedding server refused"},
    )
    return job.job_id


def test_the_cli_lists_and_explains_a_dead_job(database):
    job_id = _dead_job(database)

    listed = execute(["list", "--status", "dead"], database=database)
    assert listed["counts"]["dead"] == 1
    assert [job["job_id"] for job in listed["jobs"]] == [job_id]

    shown = execute(["show", job_id], database=database)
    assert shown["job"]["status"] == "dead"
    assert [event["type"] for event in shown["events"]] == ["job_dead"]
    assert shown["events"][0]["payload"]["error_detail"] == "embedding server refused"


def test_the_cli_requeues_a_dead_job_with_a_fresh_attempt_count(database):
    job_id = _dead_job(database)

    requeued = execute(["requeue", job_id], database=database)

    assert requeued["job"]["status"] == "queued"
    assert requeued["job"]["attempts"] == 0
    assert jobs.status_counts(database)["dead"] == 0
    # The claim path can now pick it up again.
    assert jobs.claim_next(database, kinds={"embed"}) is not None


def test_requeue_refuses_a_live_job(database):
    jobs.enqueue(database, kind="embed", payload={})
    (job,) = jobs.list_all(database)

    with pytest.raises(SystemExit):
        execute(["requeue", job.job_id], database=database)


def test_show_reports_an_unknown_job(database):
    with pytest.raises(SystemExit):
        execute(["show", "job_missing"], database=database)


def test_events_are_filtered_to_the_requested_job(database):
    first = _dead_job(database)
    jobs.enqueue(database, kind="extract", payload={})
    other = next(job for job in jobs.list_all(database) if job.job_id != first)
    jobs.fail(database, other, max_attempts=0, trace_id="trace_test", session_id=None)

    shown = execute(["show", first], database=database)

    assert len(events.list_by_types(database, ("job_failed", "job_dead"))) == 2
    assert [event["payload"]["job_id"] for event in shown["events"]] == [first]
