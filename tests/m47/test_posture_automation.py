"""Phase 12 M47 acceptance: the posture cadence runs itself, and stamps nothing it cannot measure.

The invariants this file owns:

1. Seeding the ratified inventory is a transcription that can be repeated —
   running it twice leaves one row per reference.
2. A cadence run evaluates only what durable state can answer: a ledger
   trigger's threshold needs an eval run, so the cadence leaves it untouched
   rather than guessing, and no kind is ever auto-crossed.
3. The worker enqueues the computation exactly when reflection is enabled and
   no run is recent — a disabled or recently-run harness enqueues nothing, and
   a leftover job completes as a no-op.
"""

from __future__ import annotations

import pytest

from harness.cli import reflection as reflection_cli
from harness.config import (
    EmbeddingSettings,
    ReflectionSettings,
    Settings,
    WorkspaceSettings,
)
from harness.jobs import handlers
from harness.llm.fake import FakeLLM
from harness.reflection.posture import compute_posture
from harness.store import events, jobs, reflection
from harness.store.db import Database
from tests.conftest import TEST_VECTOR_DIMENSION


@pytest.fixture
def cli_settings(tmp_path) -> Settings:
    return Settings(
        embeddings=EmbeddingSettings(dimension=TEST_VECTOR_DIMENSION),
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        reflection=ReflectionSettings(enabled=True),
    )


def _deps(database: Database, fake_llm: FakeLLM, *, enabled: bool) -> handlers.JobDeps:
    return handlers.JobDeps(
        database=database,
        llm=fake_llm,
        registry=None,
        artifact_memory_settings=None,
        lifecycle_settings=None,
        reflection_settings=ReflectionSettings(enabled=enabled),
        embedding_dimension=TEST_VECTOR_DIMENSION,
        embedding_document_prefix="",
        recent_turn_budget=None,
        core_memory_budget=1500,
        large_diff_fraction=0.30,
    )


def _schedule(database: Database, **overrides) -> None:
    jobs.schedule_maintenance(
        database,
        recent_turn_budget=1000,
        consolidation_trigger_sessions=5,
        **overrides,
    )


def _queued_posture(database: Database) -> jobs.Job | None:
    return jobs.claim_next(database, kinds={"posture_computation"})


def test_seeding_the_ratified_inventory_is_idempotent(
    database: Database, cli_settings: Settings
) -> None:
    """Re-seeding transcribes nothing twice: `reference` is what identifies a row."""
    first = reflection_cli.execute(["seed"], database=database, settings=cli_settings)
    assert len(first["created"]) == len(reflection_cli.SEED_WATCHES)
    assert first["skipped"] == []

    second = reflection_cli.execute(["seed"], database=database, settings=cli_settings)
    assert second["created"] == []
    assert len(second["skipped"]) == len(reflection_cli.SEED_WATCHES)

    watches = reflection.list_watches(database)
    assert len(watches) == len(reflection_cli.SEED_WATCHES)
    assert len({item.reference for item in watches}) == len(watches)


def test_the_cadence_evaluates_only_what_durable_state_can_answer(
    database: Database, cli_settings: Settings
) -> None:
    """Posture and risk-review watches are stamped; ledger triggers are not, and none cross."""
    reflection_cli.execute(["seed"], database=database, settings=cli_settings)

    result = compute_posture(database, settings=cli_settings.reflection, trace_id="trace_00000001")

    assert result.crossings == []
    by_kind = {
        kind: [item for item in result.watch_evaluations if item.kind == kind]
        for kind in reflection.WATCH_KINDS
    }
    assert by_kind["ledger_trigger"] and not any(
        item.evaluated for item in by_kind["ledger_trigger"]
    )
    assert by_kind["risk_review"] and all(item.evaluated for item in by_kind["risk_review"])
    assert by_kind["posture"] and all(item.evaluated for item in by_kind["posture"])

    stored = {item.reference: item for item in reflection.list_watches(database)}
    assert all(item.crossed_at is None for item in stored.values())
    assert stored["PHASE4 §7 item A"].last_evaluated_at is None
    assert stored["posture computation cadence"].last_evaluated_at is not None
    assert stored["RISKS GPU headroom"].last_evaluated_at is not None

    assert result.report["watch_count"] == len(reflection_cli.SEED_WATCHES)
    assert [event.type for event in events.list_by_types(database, ("posture_computed",))] == [
        "posture_computed"
    ]


def test_the_operator_feeds_in_what_the_cadence_cannot_measure(
    database: Database, cli_settings: Settings
) -> None:
    """A ledger trigger crosses only when a human says the measured metric crossed."""
    reflection_cli.execute(["seed"], database=database, settings=cli_settings)
    trigger = next(
        item
        for item in reflection.list_watches(database, kind="ledger_trigger")
        if item.reference == "PHASE4 §7 item B"
    )

    held = reflection_cli.execute(
        ["evaluate", trigger.watch_id, "--not-crossed"],
        database=database,
        settings=cli_settings,
    )
    assert held["newly_crossed"] is False
    assert held["watch"]["crossed_at"] is None
    assert held["watch"]["last_evaluated_at"] is not None

    crossed = reflection_cli.execute(
        ["evaluate", trigger.watch_id, "--crossed"],
        database=database,
        settings=cli_settings,
    )
    assert crossed["newly_crossed"] is True
    assert crossed["watch"]["crossed_at"] is not None


def test_maintenance_enqueues_the_computation_only_when_it_is_due(database: Database) -> None:
    """Enabled and never run: one job. Disabled, or run inside the interval: none."""
    _schedule(database, reflection_enabled=False)
    assert _queued_posture(database) is None

    _schedule(database, reflection_enabled=True, posture_computation_interval_s=604_800)
    job = _queued_posture(database)
    assert job is not None
    jobs.complete(database, job.job_id)

    # The completed row is recent, so the next sweep enqueues nothing.
    _schedule(database, reflection_enabled=True, posture_computation_interval_s=604_800)
    assert _queued_posture(database) is None

    # A zero interval puts the cutoff after the completed row, so it is due again:
    # the guard is the row's age against the interval, not the row's existence.
    _schedule(database, reflection_enabled=True, posture_computation_interval_s=0)
    assert _queued_posture(database) is not None


@pytest.mark.asyncio
async def test_a_leftover_job_is_a_no_op_once_reflection_is_disabled(
    database: Database, fake_llm: FakeLLM, cli_settings: Settings
) -> None:
    """Disabling reflection stops the cadence, including for work already queued."""
    reflection_cli.execute(["seed"], database=database, settings=cli_settings)
    job_id = jobs.enqueue(database, kind="posture_computation", payload={})
    job = jobs.claim_next(database, kinds={"posture_computation"})
    assert job is not None and job.job_id == job_id

    await handlers.handle_posture_computation(
        _deps(database, fake_llm, enabled=False), job, "trace_00000001"
    )
    assert events.list_by_types(database, ("posture_computed",)) == []
    assert all(item.last_evaluated_at is None for item in reflection.list_watches(database))

    await handlers.handle_posture_computation(
        _deps(database, fake_llm, enabled=True), job, "trace_00000001"
    )
    assert len(events.list_by_types(database, ("posture_computed",))) == 1
