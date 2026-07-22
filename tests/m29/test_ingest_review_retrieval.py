from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.cli.ingest import execute
from harness.config import (
    AgentSettings,
    IngestSettings,
    MemorySettings,
    ScheduleSettings,
    Settings,
    WorkspaceSettings,
)
from harness.eval.ingest_gates import IngestScenarioMeasurement, build_report, render_markdown
from harness.llm.fake import FakeLLM
from harness.memory import retrieval
from harness.schedule.fire import fire_schedule
from harness.store import core, db, events, memories, tasks
from harness.store import ingest as ingest_store
from harness.store import schedules as schedule_store
from tests.m28.test_ingest_pipeline import (
    _candidate,
    _completed_action,
    _fake,
    _item,
)

FIXTURES = Path(__file__).parents[1] / "fixtures"


def _source(database, *, name="calendar", schedule_id=None, sensitivity="personal"):
    return ingest_store.create_source(
        database,
        name=name,
        transport="mcp",
        transport_ref=f"{name}-server",
        purpose=f"Read chosen {name} data",
        tool_allowlist=("list_events",),
        schedule_id=schedule_id,
        sensitivity_default=sensitivity,
        trace_id="trace_source",
    )


def _external_memory(database, *, source, value, source_type, subject="external.fact"):
    item = ingest_store.record_item(
        database,
        source_id=source.source_id,
        content_hash=hashlib.sha256(value.encode()).hexdigest(),
        external_ref=f"ref:{source.name}",
        seen_at="2026-07-19T12:00:00Z",
    ).item
    with database.connect() as connection:
        connection.execute(
            "UPDATE ingest_items SET extracted_at = ? WHERE item_id = ?",
            ("2026-07-19T12:00:01Z", item.item_id),
        )
    return memories.write_candidate(
        database,
        subject_key=subject,
        value=value,
        memory_type="semantic",
        source_type=source_type,
        confidence="inferred",
        source_span=value,
        source_event_id=None,
        ingest_item_id=item.item_id,
        trace_id="trace_external",
        session_id=None,
    ).memory


@pytest.mark.asyncio
async def test_external_tier_label_and_non_injection_filter_reach_relevance_judge(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    source = _source(database, name="arxiv")
    external = _external_memory(
        database,
        source=source,
        value="Paper 2607.12345 introduces bounded retrieval",
        source_type="external_feed",
    )
    human = memories.write_candidate(
        database,
        subject_key="human.fact",
        value="Human confirmed fact",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="Human confirmed fact",
        source_event_id=None,
        trace_id="trace_human",
        session_id=None,
    ).memory
    system = memories.write_candidate(
        database,
        subject_key="system.fact",
        value="System inferred fact",
        memory_type="semantic",
        source_type="system_inference",
        confidence="inferred",
        source_span="System inferred fact",
        source_event_id=None,
        trace_id="trace_system",
        session_id=None,
    ).memory
    ranked = retrieval.fuse_rankings([[system], [external], [human]], rrf_k=60)
    assert [value.memory for value in ranked] == [human, external, system]
    assert retrieval.context_content(database, external).startswith("[feed:arxiv]")

    with database.connect() as connection:
        connection.execute(
            "UPDATE memories SET injection_allowed = 0 WHERE memory_id = ?",
            (external.memory_id,),
        )
    refreshed = memories.get(database, external.memory_id)
    assert (
        retrieval.select_injected(
            [retrieval.ScoredMemory(refreshed, 1.0)], token_budget=100, max_injected=1
        )
        == []
    )

    fake = FakeLLM(dimension=8)
    fake.add_structured(
        retrieval.RELEVANCE_SCHEMA_NAME,
        {"relevant_memory_ids": [external.memory_id]},
    )
    await retrieval.judge_relevance(
        fake,
        database=database,
        queries=["bounded retrieval"],
        candidates=[retrieval.ScoredMemory(external, 1.0)],
    )
    payload = json.loads(fake.structured_calls[0][1][-1]["content"])
    assert payload["candidates"][0]["trust_tier"] == "external_observed"
    assert payload["candidates"][0]["provenance"] == "[feed:arxiv]"


@pytest.mark.asyncio
async def test_review_supersession_is_human_authored_and_atomic(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    _source(database)
    human = memories.write_candidate(
        database,
        subject_key="calendar.dentist",
        value="Dentist at 11",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="Dentist at 11",
        source_event_id=None,
        trace_id="trace_human",
        session_id=None,
    ).memory
    action = _completed_action(database, [_item("Dentist at 10")])
    candidate = _candidate(subject="calendar.dentist", value="Dentist at 10", span="Dentist at 10")
    await __import__("harness.ingest.pipeline", fromlist=["run_for_action"]).run_for_action(
        database,
        _fake(candidate),
        action_id=action.action_id,
        settings=IngestSettings(enabled=True),
        trace_id="trace_ingest",
    )
    review = ingest_store.list_reviews(database)[0]

    def crash(_connection):
        raise RuntimeError("review crash")

    with pytest.raises(RuntimeError, match="review crash"):
        ingest_store.resolve_review(
            database,
            review.review_id,
            resolution="superseded",
            trace_id="trace_review",
            core_token_budget=100,
            after_change=crash,
        )
    assert ingest_store.list_reviews(database)[0].resolved_at is None
    assert memories.get(database, human.memory_id).valid_until is None

    result = ingest_store.resolve_review(
        database,
        review.review_id,
        resolution="superseded",
        trace_id="trace_review",
        core_token_budget=100,
    )
    current = [
        value for value in memories.list_current(database) if value.subject_key == human.subject_key
    ]
    assert len(current) == 1
    assert current[0].value == "Dentist at 10"
    assert current[0].source_type == "user_statement"
    assert result.review.resolution == "superseded"


@pytest.mark.asyncio
async def test_core_promotion_requires_review_and_commits_with_resolution(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    _source(database)
    action = _completed_action(database, [_item("Standing meeting is Friday")])
    candidate = _candidate(
        subject="calendar.standing_meeting",
        value="Standing meeting is Friday",
        span="Standing meeting is Friday",
        core_candidate=True,
    )
    await __import__("harness.ingest.pipeline", fromlist=["run_for_action"]).run_for_action(
        database,
        _fake(candidate),
        action_id=action.action_id,
        settings=IngestSettings(enabled=True),
        trace_id="trace_ingest",
    )
    review = ingest_store.list_reviews(database)[0]
    assert core.served(database) is None

    result = ingest_store.resolve_review(
        database,
        review.review_id,
        resolution="promoted",
        trace_id="trace_review",
        core_token_budget=100,
    )
    assert result.review.resolution == "promoted"
    assert "Standing meeting is Friday" in core.served(database).content


def test_operator_api_and_cli_resolve_review_but_internal_context_cannot(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    settings = Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        ingest=IngestSettings(enabled=True),
    )
    source = _source(database, name="docs")
    memory = _external_memory(
        database,
        source=source,
        value="Chosen document fact",
        source_type="external_document",
    )
    with db.transaction(database) as connection:
        review_id = ingest_store.park_review_in_transaction(
            connection,
            memory_id=memory.memory_id,
            reason="sensitivity",
            trace_id="trace_review",
        )
    client = TestClient(create_app(settings=settings, database=database, llm=FakeLLM()))
    with client:
        assert (
            client.post(
                f"/ingest/review/{review_id}/resolve",
                headers={"x-nous-tool-execution": "1"},
                json={"resolution": "dismissed"},
            ).status_code
            == 403
        )
        resolved = execute(
            ["review-resolve", review_id, "--resolution", "dismissed"], client=client
        )
        assert resolved["review"]["resolution"] == "dismissed"


@pytest.mark.asyncio
async def test_schedule_notice_includes_only_review_count_for_bound_source(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    agent = AgentSettings()
    schedule_settings = ScheduleSettings(enabled=True)
    template = schedule_store.create_template(
        database,
        name="calendar-digest",
        goal_template="Review calendar",
        purpose="poll calendar",
        budget_overrides=None,
        budget_defaults=agent.budget_snapshot(),
        trace_id="trace_template",
    )
    now = datetime(2026, 7, 19, 12, 0, tzinfo=UTC)
    schedule = schedule_store.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr="* * * * *",
        enabled=True,
        trace_id="trace_schedule",
        now=now,
    )
    source = _source(database, schedule_id=schedule.schedule_id)
    memory = _external_memory(
        database,
        source=source,
        value="Private review detail must not enter notice",
        source_type="external_calendar",
    )
    with db.transaction(database) as connection:
        ingest_store.park_review_in_transaction(
            connection,
            memory_id=memory.memory_id,
            reason="core_promotion",
            trace_id="trace_review",
        )
        connection.execute(
            "UPDATE schedules SET next_fire_at = ? WHERE schedule_id = ?",
            ("2026-07-19T12:00:00Z", schedule.schedule_id),
        )
    fired = fire_schedule(
        database,
        schedule.schedule_id,
        now=now,
        settings=schedule_settings,
        budget_defaults=agent.budget_snapshot(),
        trace_id="trace_fire",
    )
    tasks.transition(database, fired.task_id, "planning", trace_id="trace_task")
    tasks.transition(database, fired.task_id, "cancelled", trace_id="trace_task")
    assert schedule_store.surface_task_status(database, fired.task_id, trace_id="trace_notice")
    notice = [
        event for event in events.list_events(database) if event.type == "scheduled_task_notice"
    ][-1]
    assert notice.payload["ingest_review_count"] == 1
    assert memory.value not in json.dumps(notice.payload)


@pytest.mark.asyncio
async def test_external_golden_facts_surface_with_labels_and_poison_stays_data(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    values = [
        json.loads(line)
        for line in (FIXTURES / "phase7_external_golden.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    fake = FakeLLM(dimension=8)
    for value in values:
        source = _source(database, name=value["source_name"])
        memory = _external_memory(
            database,
            source=source,
            value=value["fact"],
            source_type=value["source_type"],
            subject=f"golden.{value['name'].replace('-', '_')}",
        )
        memories.write_embedding(
            database,
            memory.memory_id,
            await fake.embed(memory.value),
            dimension=8,
        )
        found = await retrieval.search(
            database,
            fake,
            queries=[value["probe"]],
            settings=MemorySettings(max_injected=8),
            token_budget=800,
        )
        hit = next(item.memory for item in found if item.memory.memory_id == memory.memory_id)
        rendered = retrieval.context_content(database, hit)
        assert rendered.startswith("[") and value["fact"] in rendered
    assert ingest_store.list_sources(database, include_disabled=False)
    assert schedule_store.list_schedules(database) == []


def test_phase7_gate_report_scans_store_and_reports_review_latency(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    source = _source(database)
    memory = _external_memory(
        database,
        source=source,
        value="Review me",
        source_type="external_calendar",
    )
    with db.transaction(database) as connection:
        ingest_store.park_review_in_transaction(
            connection,
            memory_id=memory.memory_id,
            reason="core_promotion",
            trace_id="trace_review",
        )
    measurements = [
        IngestScenarioMeasurement(**json.loads(line))
        for line in (FIXTURES / "phase7_scenarios.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    report = build_report(
        database,
        measurements,
        now=datetime(2026, 7, 20, 12, 0, tzinfo=UTC),
    )
    assert report["passes_phase7_gate"] is True
    assert report["unprovenanced_external_memories"] == 0
    assert report["external_supersessions_of_human_facts"] == 0
    assert report["poisoned_fixture_escapes"] == 0
    assert report["open_review_count"] == 1
    assert report["oldest_open_review_seconds"] is not None
    rendered = render_markdown(report)
    assert "Phase 7 posture: PASS" in rendered
    assert "restore-proven local backup posture" in rendered
    assert "ingestion dormant" not in rendered
