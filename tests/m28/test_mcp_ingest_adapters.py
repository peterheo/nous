from __future__ import annotations

import json

import pytest

from harness.config import AgentSettings, IngestSettings
from harness.ingest import adapters, pipeline
from harness.llm.fake import FakeLLM
from harness.store import db, memories, tasks
from harness.store import ingest as ingest_store


def _completed_action(database, *, tool_id: str, output: object):
    task = tasks.create(
        database,
        goal="Read one approved external source",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_action",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_action")
    plan = tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "Read source",
                "tools": [tool_id],
                "completion_criteria": [
                    {
                        "text": "Source returned",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            }
        ],
        trace_id="trace_action",
    )
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=tasks.get_steps(database, plan.plan_id)[0].step_id,
        tool_id=tool_id,
        arguments={"url": "https://example.com/report"},
        idempotency_key=f"{task.task_id}:{tool_id}",
        trace_id="trace_action",
    )
    return tasks.complete_action(
        database,
        action.action_id,
        receipt={
            "ok": True,
            "error": None,
            "output": {"mcp_result": output},
            "tool_id": tool_id,
            "truncated": False,
        },
        ok=True,
        trace_id="trace_action",
    )


def _source(database, *, server: str, tools: tuple[str, ...]):
    return ingest_store.create_source(
        database,
        name=f"{server}-documents",
        transport="mcp",
        transport_ref=server,
        purpose=f"Read approved documents through {server}",
        tool_allowlist=tools,
        schedule_id=None,
        sensitivity_default="public",
        trace_id="trace_source",
    )


def test_extraction_schema_bounds_candidates_and_each_text_field():
    memories_schema = pipeline.INGEST_EXTRACTION_SCHEMA["properties"]["memories"]
    candidate_schema = memories_schema["items"]["properties"]

    assert memories_schema["maxItems"] == 3
    assert candidate_schema["subject_key"]["maxLength"] == 120
    assert candidate_schema["subject_key"]["pattern"] == r"^[a-z0-9][a-z0-9_.-]{0,119}$"
    assert candidate_schema["value"]["maxLength"] == 400
    assert candidate_schema["source_span"]["maxLength"] == 400
    assert pipeline.INGEST_EXTRACTION_MAX_OUTPUT_TOKENS == 1_200
    assert adapters.MAX_DOCUMENT_CHARS == 12_000
    assert "lowercase dotted key" in pipeline.INGEST_EXTRACTION_PROMPT
    assert "one exact contiguous substring" in pipeline.INGEST_EXTRACTION_PROMPT


def test_exa_contents_string_receipt_projects_one_bounded_document(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    source = _source(database, server="exa", tools=("get_contents",))
    action = _completed_action(
        database,
        tool_id="mcp.exa.get_contents",
        output=json.dumps(
            {
                "results": [
                    {
                        "title": "Project Orchid status",
                        "text": "Project Orchid review is October 15, 2026.",
                        "url": "https://example.com/orchid",
                    }
                ],
                "truncated": False,
            }
        ),
    )

    items = adapters.normalize_action(action, source)

    assert items == (
        adapters.NormalizedItem(
            external_ref="https://example.com/orchid",
            content="Project Orchid status\n\nProject Orchid review is October 15, 2026.",
            seen_at=action.updated_at,
            expected_source_type="external_document",
        ),
    )


def test_search_results_project_stable_public_document_items(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    exa = _source(database, server="exa", tools=("search",))
    exa_search = _completed_action(
        database,
        tool_id="mcp.exa.search",
        output={
            "results": [
                {
                    "author": "SQLite",
                    "published_date": "2026-04-13",
                    "score": 0.9,
                    "title": "SQLite WAL Guide",
                    "url": "https://sqlite.org/wal.html",
                }
            ]
        },
    )
    assert adapters.normalize_action(exa_search, exa) == (
        adapters.NormalizedItem(
            external_ref="https://sqlite.org/wal.html",
            content=("Title: SQLite WAL Guide\nAuthor: SQLite\nPublished: 2026-04-13\nScore: 0.9"),
            seen_at=exa_search.updated_at,
            expected_source_type="external_document",
        ),
    )

    firecrawl = _source(database, server="firecrawl", tools=("search",))
    firecrawl_search = _completed_action(
        database,
        tool_id="mcp.firecrawl.search",
        output={
            "results": [
                {
                    "title": "Release notes",
                    "url": "https://example.com/releases",
                    "description": "Version 3 ships Friday.",
                }
            ]
        },
    )
    assert adapters.normalize_action(firecrawl_search, firecrawl) == (
        adapters.NormalizedItem(
            external_ref="https://example.com/releases",
            content="Title: Release notes\nDescription: Version 3 ships Friday.",
            seen_at=firecrawl_search.updated_at,
            expected_source_type="external_document",
        ),
    )


def test_firecrawl_scrape_and_calendar_list_project_source_specific_items(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    firecrawl = _source(database, server="firecrawl", tools=("scrape",))
    scrape = _completed_action(
        database,
        tool_id="mcp.firecrawl.scrape",
        output=json.dumps(
            {
                "title": "Release notes",
                "url": "https://example.com/releases",
                "markdown": "Version 3 ships Friday.",
                "truncated": False,
            }
        ),
    )
    assert adapters.normalize_action(scrape, firecrawl)[0].content == (
        "Release notes\n\nVersion 3 ships Friday."
    )

    calendar_source = _source(database, server="gcal", tools=("list_events",))
    calendar = _completed_action(
        database,
        tool_id="mcp.gcal.list_events",
        output={
            "results": [
                {
                    "description": "Discuss next steps",
                    "end": "2026-07-25T11:00:00-04:00",
                    "event_id": "0123456789abcdef",
                    "location": "Room 2",
                    "start": "2026-07-25T10:00:00-04:00",
                    "status": "confirmed",
                    "summary": "Therapy session",
                },
                {"event_id": "", "summary": "Missing stable ID"},
            ]
        },
    )
    assert adapters.normalize_action(calendar, calendar_source) == (
        adapters.NormalizedItem(
            external_ref="gcal:event:0123456789abcdef",
            content=(
                "Summary: Therapy session\nStart: 2026-07-25T10:00:00-04:00\n"
                "End: 2026-07-25T11:00:00-04:00\nDescription: Discuss next steps\n"
                "Location: Room 2\nStatus: confirmed"
            ),
            seen_at=calendar.updated_at,
            expected_source_type="external_calendar",
        ),
    )


def test_dotted_tool_name_matches_allowlist_and_projects_native_items(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    source = _source(database, server="feeds", tools=("items.list",))
    action = _completed_action(
        database,
        tool_id="mcp.feeds.items.list",
        output={
            "items": [
                {
                    "external_ref": "https://example.com/feed/1",
                    "content": "Release 3 ships Friday.",
                    "seen_at": "2026-07-22T00:00:00Z",
                }
            ]
        },
    )

    assert pipeline.is_source_action(database, action) is True
    assert adapters.normalize_action(action, source) == (
        adapters.NormalizedItem(
            external_ref="https://example.com/feed/1",
            content="Release 3 ships Friday.",
            seen_at="2026-07-22T00:00:00Z",
        ),
    )


def test_source_tool_allowlist_scopes_matching_and_rejects_malformed_values(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    source = _source(database, server="exa", tools=("get_contents",))
    contents = _completed_action(database, tool_id="mcp.exa.get_contents", output="{}")
    search = _completed_action(database, tool_id="mcp.exa.search", output={"results": []})

    assert source.tool_allowlist == ("get_contents",)
    assert pipeline.is_source_action(database, contents) is True
    assert pipeline.is_source_action(database, search) is False
    with pytest.raises(ValueError, match="tool allowlist"):
        _source(database, server="empty", tools=())
    with pytest.raises(ValueError, match="invalid ingest tool"):
        _source(database, server="bad", tools=("../../escape",))


@pytest.mark.asyncio
async def test_adapter_enforces_external_document_type_before_commit(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    _source(database, server="exa", tools=("get_contents",))
    action = _completed_action(
        database,
        tool_id="mcp.exa.get_contents",
        output=json.dumps(
            {
                "results": [
                    {
                        "title": "Project Orchid status",
                        "text": "Project Orchid review is October 15, 2026.",
                        "url": "https://example.com/orchid",
                    }
                ]
            }
        ),
    )
    fake = FakeLLM()
    fake.add_structured(
        pipeline.INGEST_EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                {
                    "subject_key": "project.orchid.review",
                    "value": "Project Orchid review is October 15, 2026.",
                    "type": "episodic",
                    "source_type": "external_calendar",
                    "source_span": "Project Orchid review is October 15, 2026.",
                    "core_candidate": False,
                },
                {
                    "subject_key": "project.orchid.review",
                    "value": "Project Orchid review is October 15, 2026.",
                    "type": "episodic",
                    "source_type": "external_document",
                    "source_span": "Project Orchid review is October 15, 2026.",
                    "core_candidate": False,
                },
            ]
        },
    )

    result = await pipeline.run_for_action(
        database,
        fake,
        action_id=action.action_id,
        settings=IngestSettings(enabled=True),
        trace_id="trace_ingest",
    )

    assert result.rejected_candidates == 1
    assert result.memories_written == 1
    stored = memories.list_current(database)
    assert len(stored) == 1
    assert stored[0].source_type == "external_document"


@pytest.mark.asyncio
async def test_calendar_adapter_enforces_external_calendar_type_before_commit(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    _source(database, server="gcal", tools=("list_events",))
    action = _completed_action(
        database,
        tool_id="mcp.gcal.list_events",
        output={
            "results": [
                {
                    "event_id": "0123456789abcdef",
                    "start": "2026-07-25T10:00:00-04:00",
                    "end": "2026-07-25T11:00:00-04:00",
                    "summary": "Therapy session",
                }
            ]
        },
    )
    fake = FakeLLM()
    fake.add_structured(
        pipeline.INGEST_EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                {
                    "subject_key": "calendar.therapy",
                    "value": "Therapy session starts at 10:00 AM.",
                    "type": "episodic",
                    "source_type": "external_document",
                    "source_span": "Summary: Therapy session",
                    "core_candidate": False,
                },
                {
                    "subject_key": "calendar.therapy",
                    "value": "Therapy session starts at 10:00 AM.",
                    "type": "episodic",
                    "source_type": "external_calendar",
                    "source_span": "Summary: Therapy session",
                    "core_candidate": False,
                },
            ]
        },
    )

    result = await pipeline.run_for_action(
        database,
        fake,
        action_id=action.action_id,
        settings=IngestSettings(enabled=True),
        trace_id="trace_ingest",
    )

    assert result.rejected_candidates == 1
    assert result.memories_written == 1
    assert memories.list_current(database)[0].source_type == "external_calendar"


def test_malformed_adapter_receipts_fail_closed(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    source = _source(database, server="exa", tools=("get_contents",))
    malformed = _completed_action(
        database,
        tool_id="mcp.exa.get_contents",
        output="not-json",
    )
    missing_ref = _completed_action(
        database,
        tool_id="mcp.exa.get_contents",
        output=json.dumps({"results": [{"title": "No URL", "text": "Fact"}]}),
    )
    oversized = _completed_action(
        database,
        tool_id="mcp.exa.get_contents",
        output="x" * (adapters.MAX_RECEIPT_TEXT_CHARS + 1),
    )
    private_ref = _completed_action(
        database,
        tool_id="mcp.exa.get_contents",
        output=json.dumps(
            {"results": [{"title": "Private", "text": "Fact", "url": "http://127.0.0.1/x"}]}
        ),
    )

    assert adapters.normalize_action(malformed, source) == ()
    assert adapters.normalize_action(missing_ref, source) == ()
    assert adapters.normalize_action(oversized, source) == ()
    assert adapters.normalize_action(private_ref, source) == ()
