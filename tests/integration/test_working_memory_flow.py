"""Working memory capture wired into the store, end to end.

Proves `harness/memory/working.py`'s capture helpers are actually reaching
`harness/store/working_memory.py` — not that the store or the redaction
detector work, which are proven in `tests/store/` and `tests/unit/`.
"""

from __future__ import annotations

from harness.config import AgentSettings, WorkingMemorySettings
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
