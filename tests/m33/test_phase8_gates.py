"""M33 acceptance: the Phase 8 posture generator scans the store and scenarios."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from harness.eval.lifecycle_gates import (
    LifecycleScenarioMeasurement,
    build_report,
    render_markdown,
)
from harness.ids import new_id
from harness.memory import lifecycle
from harness.store import contradictions, db, memories

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
PAST = "2026-07-01T00:00:00Z"
NOW = datetime(2026, 7, 24, 12, 0, tzinfo=UTC)


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _write(database, subject, value, *, partition="personal", lifecycle_valid_until=None):
    result = memories.write_candidate(
        database,
        subject_key=subject,
        value=value,
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span=value,
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
        partition=partition,
        validity_class="volatile" if lifecycle_valid_until else "durable",
        lifecycle_valid_until=lifecycle_valid_until,
    )
    assert result.memory is not None
    return result.memory


def _measurements():
    return [
        LifecycleScenarioMeasurement(**json.loads(line))
        for line in (FIXTURES / "phase8_scenarios.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_report_measures_expiry_digests_partitions_and_deletions(database):
    expired = _write(database, "plan.sublet", "subletting the flat", lifecycle_valid_until=PAST)
    _write(database, "profile.city", "lives in Falls Church")
    _write(database, "project.atlas", "leads the Atlas migration", partition="work")
    lifecycle.sweep(database, trace_id=new_id("trace"), now="2026-07-24T12:00:00Z")
    assert memories.get(database, expired.memory_id).lifecycle_status == "stale"

    a = _write(database, "profile.gym", "gym on Mondays")
    b = _write(database, "profile.gym.alt", "gym on Fridays")
    contradictions.record_pair(
        database,
        memory_id_a=a.memory_id,
        memory_id_b=b.memory_id,
        max_items=20,
        trace_id=new_id("trace"),
    )

    report = build_report(database, _measurements(), now=NOW)

    assert report["expiry_counts"]["volatile"]["stale"] == 1
    assert report["expiry_counts"]["durable"]["active"] >= 3
    assert report["open_digest_count"] == 1
    assert report["unresolved_item_count"] == 1
    assert report["oldest_open_digest_seconds"] is not None
    assert report["cross_partition_supersessions"] == 0
    assert report["cross_partition_injections"] == 0
    assert report["lifecycle_deletions"] == 0
    assert report["partition_scenarios"] > 0
    assert report["passes_phase8_gate"] is True
    # Shape only: no memory content anywhere in the report.
    assert "subletting" not in json.dumps(report)
    assert "Atlas" not in json.dumps(report)


def test_report_fails_when_a_deletion_rides_a_lifecycle_trace(database):
    memory = _write(database, "plan.sublet", "subletting the flat", lifecycle_valid_until=PAST)
    trace_id = new_id("trace")
    lifecycle.sweep(database, trace_id=trace_id, now="2026-07-24T12:00:00Z")
    # A deletion sharing the sweep's trace is exactly the stop-line breach the
    # gate exists to catch (§9: no automatic deletion for a lifecycle reason).
    memories.delete(database, memory.memory_id, trace_id=trace_id)

    report = build_report(database, _measurements(), now=NOW)
    assert report["lifecycle_deletions"] == 1
    assert report["passes_phase8_gate"] is False
    assert "Phase 8 posture: FAIL" in render_markdown(report)


def test_rendered_report_states_the_dormant_posture(database):
    report = build_report(database, _measurements(), now=NOW)
    rendered = render_markdown(report)
    assert "Phase 8 posture: PASS" in rendered
    assert "Cross-partition leaks" in rendered
    assert "Automatic deletions" in rendered
    assert "dormant" in rendered
