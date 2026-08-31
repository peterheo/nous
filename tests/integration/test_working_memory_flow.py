"""Working memory capture wired into the store, end to end.

Proves `harness/memory/working.py`'s capture helpers are actually reaching
`harness/store/working_memory.py` — not that the store or the redaction
detector work, which are proven in `tests/store/` and `tests/unit/`. Also
proves the retrieval seam: a captured tool result is retrievable by content
query, with lexical relevance able to outrank recency.
"""

from __future__ import annotations

from harness.config import AgentSettings, WorkingMemorySettings
from harness.context.assemble import ContextItem
from harness.memory import working
from harness.store import sessions, tasks, working_memory

BUDGETS = AgentSettings().budget_snapshot()
TRACE = "trace_working_memory_flow"


def make_task(database):
    session = sessions.create(database)
    task = tasks.create(database, goal="Investigate", budgets=BUDGETS, trace_id=TRACE)
    return session.session_id, task.task_id


async def test_capture_tool_result_creates_entry(database):
    session_id, task_id = make_task(database)
    settings = WorkingMemorySettings(enabled=True)

    entry = await working.capture_action_result(
        database,
        task_id=task_id,
        session_id=session_id,
        action_id=None,
        step_id="step_1",
        tool_id="web_fetch",
        receipt={"status": "ok", "body": "hello"},
        ok=True,
        settings=settings,
    )

    assert entry is not None
    row = working_memory.get(database, entry.entry_id)
    assert row.task_id == task_id
    assert row.entry_type == "tool_result"
    assert row.tool_id == "web_fetch"
    assert row.metadata == {"ok": True, "status": "completed"}


async def test_capture_agent_note_creates_entry(database):
    session_id, task_id = make_task(database)
    settings = WorkingMemorySettings(enabled=True)
    enqueued: list[dict] = []

    def enqueue_embed(**kwargs):
        enqueued.append(kwargs)

    entry = await working.capture_agent_note(
        database,
        task_id=task_id,
        session_id=session_id,
        step_id="step_1",
        note="the target host requires an API key header",
        settings=settings,
        enqueue_embed=enqueue_embed,
    )

    assert entry is not None
    row = working_memory.get(database, entry.entry_id)
    assert row.entry_type == "agent_note"
    assert row.content == "the target host requires an API key header"
    assert enqueued == [{"kind": "embed_working_memory", "payload": {"entry_id": entry.entry_id}}]


async def test_repeating_a_note_does_not_enqueue_a_second_embed(database):
    session_id, task_id = make_task(database)
    settings = WorkingMemorySettings(enabled=True)
    enqueued: list[dict] = []

    def enqueue_embed(**kwargs):
        enqueued.append(kwargs)

    first = await working.capture_agent_note(
        database,
        task_id=task_id,
        session_id=session_id,
        step_id="step_1",
        note="the target host requires an API key header",
        settings=settings,
        enqueue_embed=enqueue_embed,
    )
    second = await working.capture_agent_note(
        database,
        task_id=task_id,
        session_id=session_id,
        step_id="step_1",
        note="the target host requires an API key header",
        settings=settings,
        enqueue_embed=enqueue_embed,
    )

    assert first is not None
    assert second is None
    assert enqueued == [{"kind": "embed_working_memory", "payload": {"entry_id": first.entry_id}}]
    assert working_memory.count_for_task(database, task_id) == 1


async def test_note_with_too_many_secrets_is_dropped(database, monkeypatch):
    from harness.memory import secrets

    session_id, task_id = make_task(database)
    settings = WorkingMemorySettings(enabled=True, max_note_redactions=1)

    class HighCountRedaction:
        value = "[REDACTED] [REDACTED]"
        count = 5
        patterns = ("aws_access_key",)

    monkeypatch.setattr(secrets, "redact", lambda value: HighCountRedaction())

    entry = await working.capture_agent_note(
        database,
        task_id=task_id,
        session_id=session_id,
        step_id=None,
        note="a note with apparent secrets",
        settings=settings,
        enqueue_embed=lambda **kwargs: None,
    )

    assert entry is None
    assert working_memory.count_for_task(database, task_id) == 0


async def test_disabled_setting_skips_capture(database):
    session_id, task_id = make_task(database)
    settings = WorkingMemorySettings(enabled=False)

    result_entry = await working.capture_action_result(
        database,
        task_id=task_id,
        session_id=session_id,
        action_id=None,
        step_id="step_1",
        tool_id="web_fetch",
        receipt={"status": "ok"},
        ok=True,
        settings=settings,
    )
    note_entry = await working.capture_agent_note(
        database,
        task_id=task_id,
        session_id=session_id,
        step_id=None,
        note="should not be captured",
        settings=settings,
        enqueue_embed=lambda **kwargs: None,
    )

    assert result_entry is None
    assert note_entry is None
    assert working_memory.count_for_task(database, task_id) == 0


async def test_captured_scan_result_is_retrieved_by_content_query(database, fake_llm):
    session_id, task_id = make_task(database)
    settings = WorkingMemorySettings(enabled=True)

    scan_entry = await working.capture_action_result(
        database,
        task_id=task_id,
        session_id=session_id,
        action_id=None,
        step_id="step_1",
        tool_id="read_file",
        receipt={
            "path": "harness/tools/paths.py",
            "content": "def resolve_workspace_path(root, requested):",
        },
        ok=True,
        settings=settings,
    )
    await working.capture_action_result(
        database,
        task_id=task_id,
        session_id=session_id,
        action_id=None,
        step_id="step_2",
        tool_id="web_fetch",
        receipt={"status": "ok", "body": "cloudy with a chance of rain tomorrow"},
        ok=True,
        settings=settings,
    )

    items = await working.search_working_memory(
        database,
        fake_llm,
        task_id=task_id,
        session_id=session_id,
        queries=["resolve_workspace_path in paths.py"],
        settings=settings,
        token_budget=4000,
    )

    assert scan_entry is not None
    assert isinstance(items[0], ContextItem)
    assert [item.source_id for item in items][0] == scan_entry.entry_id
    assert "resolve_workspace_path" in items[0].content
    assert items[0].kind == "working_memory"
