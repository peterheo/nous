"""Working memory persistence: the ring buffer, scope isolation, and escalation.

`working_memory` holds task-scoped intermediate findings and tool results —
not durable facts (`harness/store/working_memory.py`'s module docstring).
Public operations only: `write`, `get`, `recent`, `escalate_scope`,
`delete_older_than`, `count_for_task`.
"""

from __future__ import annotations

import pytest

from harness.config import AgentSettings
from harness.store import sessions, tasks, working_memory

BUDGETS = AgentSettings().budget_snapshot()


def make_task(database, trace_id, *, session_id=None):
    session = session_id or sessions.create(database).session_id
    task = tasks.create(database, goal="Investigate", budgets=BUDGETS, trace_id=trace_id)
    return session, task.task_id


def write(database, task_id, session_id, **kwargs):
    kwargs.setdefault("scope", "task")
    kwargs.setdefault("entry_type", "tool_result")
    kwargs.setdefault("content", "some content")
    kwargs.setdefault("max_entries_per_task", 200)
    return working_memory.write(
        database, task_id=task_id, session_id=session_id, **kwargs
    )


def test_an_identical_agent_note_is_written_once_per_task(database, trace_id):
    session_id, task_id = make_task(database, trace_id)

    first = write(database, task_id, session_id, entry_type="agent_note", content="dup note")
    second = write(database, task_id, session_id, entry_type="agent_note", content="dup note")

    assert second is None
    assert working_memory.count_for_task(database, task_id) == 1
    assert working_memory.get(database, first.entry_id).entry_id == first.entry_id

    other_session_id, other_task_id = make_task(database, trace_id)
    third = write(
        database, other_task_id, other_session_id, entry_type="agent_note", content="dup note"
    )

    assert third is not None
    assert working_memory.count_for_task(database, other_task_id) == 1


def test_identical_tool_results_are_both_kept(database, trace_id):
    session_id, task_id = make_task(database, trace_id)

    first = write(database, task_id, session_id, entry_type="tool_result", content="same result")
    second = write(database, task_id, session_id, entry_type="tool_result", content="same result")

    assert first is not None
    assert second is not None
    assert first.entry_id != second.entry_id
    assert working_memory.count_for_task(database, task_id) == 2


def test_write_and_get(database, trace_id):
    session_id, task_id = make_task(database, trace_id)

    written = write(
        database,
        task_id,
        session_id,
        entry_type="agent_note",
        content="the API returned a 429",
        step_id="step_1",
        tool_id="web_fetch",
        metadata={"ok": True},
    )
    fetched = working_memory.get(database, written.entry_id)

    assert fetched.entry_id == written.entry_id
    assert fetched.task_id == task_id
    assert fetched.session_id == session_id
    assert fetched.scope == "task"
    assert fetched.entry_type == "agent_note"
    assert fetched.step_id == "step_1"
    assert fetched.tool_id == "web_fetch"
    assert fetched.content == "the API returned a 429"
    assert fetched.metadata == {"ok": True}
    assert fetched.token_estimate > 0


def test_ring_buffer_prune(database, trace_id):
    session_id, task_id = make_task(database, trace_id)
    max_entries = 3

    written = [
        write(database, task_id, session_id, content=f"entry {i}", max_entries_per_task=max_entries)
        for i in range(5)
    ]

    remaining = working_memory.recent(
        database, task_id=task_id, session_id=session_id, limit=10
    )
    assert working_memory.count_for_task(database, task_id) == max_entries
    remaining_ids = {entry.entry_id for entry in remaining}
    # The three newest survive; the two oldest are pruned.
    assert remaining_ids == {e.entry_id for e in written[-max_entries:]}
    for oldest in written[: len(written) - max_entries]:
        with pytest.raises(working_memory.WorkingEntryNotFoundError):
            working_memory.get(database, oldest.entry_id)


def test_scope_filter_isolation(database, trace_id):
    session_id, task_a = make_task(database, trace_id)
    _, task_b = make_task(database, trace_id, session_id=session_id)

    task_only = write(database, task_a, session_id, scope="task", content="task a only")
    session_scoped = write(database, task_a, session_id, scope="session", content="visible to session")

    a_visible = working_memory.recent(database, task_id=task_a, session_id=session_id, limit=10)
    b_visible = working_memory.recent(database, task_id=task_b, session_id=session_id, limit=10)

    a_ids = {entry.entry_id for entry in a_visible}
    b_ids = {entry.entry_id for entry in b_visible}
    assert task_only.entry_id in a_ids
    assert task_only.entry_id not in b_ids
    assert session_scoped.entry_id in a_ids
    assert session_scoped.entry_id in b_ids


def test_escalate_scope_idempotent(database, trace_id):
    session_id, task_id = make_task(database, trace_id)
    entry = write(database, task_id, session_id, scope="task")

    escalated = working_memory.escalate_scope(database, entry.entry_id, trace_id=trace_id)
    assert escalated.scope == "session"

    again = working_memory.escalate_scope(database, entry.entry_id, trace_id=trace_id)
    assert again.scope == "session"
    assert again.entry_id == escalated.entry_id

    no_session_entry = write(database, task_id, None, scope="task")
    with pytest.raises(ValueError):
        working_memory.escalate_scope(database, no_session_entry.entry_id, trace_id=trace_id)


def test_recent_ordering(database, trace_id):
    session_id, task_id = make_task(database, trace_id)
    first = write(database, task_id, session_id, content="first")
    second = write(database, task_id, session_id, content="second")
    third = write(database, task_id, session_id, content="third")

    ordered = working_memory.recent(database, task_id=task_id, session_id=session_id, limit=10)

    assert [entry.entry_id for entry in ordered] == [
        third.entry_id,
        second.entry_id,
        first.entry_id,
    ]


def test_delete_older_than(database, trace_id):
    session_id, task_id = make_task(database, trace_id)
    old = write(database, task_id, session_id, content="old")
    new = write(database, task_id, session_id, content="new")

    deleted = working_memory.delete_older_than(database, cutoff=new.created_at)

    assert deleted == 1
    with pytest.raises(working_memory.WorkingEntryNotFoundError):
        working_memory.get(database, old.entry_id)
    assert working_memory.get(database, new.entry_id).entry_id == new.entry_id


def test_count_for_task(database, trace_id):
    session_id, task_id = make_task(database, trace_id)
    _, other_task_id = make_task(database, trace_id, session_id=session_id)

    for i in range(4):
        write(database, task_id, session_id, content=f"entry {i}")
    write(database, other_task_id, session_id, content="unrelated")

    assert working_memory.count_for_task(database, task_id) == 4
