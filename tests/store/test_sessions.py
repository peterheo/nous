"""Sessions and the turn-commit transaction contract (BUILD_SPEC §5.1).

Invariant 1 and 3 from ``tests/store/CLAUDE.md``: a turn pair, the session
counter, the ``turn_committed`` event and the extraction job all commit
together or not at all, and a commit never lands against a transcript
version the generation did not observe.
"""

from __future__ import annotations

import sqlite3

import pytest

from harness.config import AgentSettings
from harness.ids import new_id
from harness.store import events, sessions, summaries, tasks
from tests.support.crash import Crash, crash_now


def commit(database, session, user="hello", assistant="hi", **kwargs):
    return sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content=user,
        assistant_content=assistant,
        trace_id=kwargs.pop("trace_id", new_id("trace")),
        **kwargs,
    )


def test_commit_persists_pair_counter_event_and_job_together(database):
    session = sessions.create(database)

    result = commit(database, session, "what is the plan", "here it is")

    turns = sessions.list_turns(database, session.session_id)
    assert [(turn.role, turn.seq) for turn in turns] == [("user", 1), ("assistant", 2)]
    assert result.session.turn_count == 1
    assert result.session.version == session.version + 1
    assert result.session.latest_committed_turn_id == result.assistant_turn.turn_id
    assert [event.type for event in events.list_events(database)] == ["turn_committed"]
    assert [job["kind"] for job in sessions.list_jobs(database)] == ["extract"]


def test_repeated_commits_extend_the_transcript_monotonically(database):
    session = sessions.create(database)

    first = commit(database, session, "one", "1")
    second = commit(database, first.session, "two", "2")

    assert [turn.seq for turn in sessions.list_turns(database, session.session_id)] == [1, 2, 3, 4]
    assert (second.session.turn_count, second.session.version) == (2, 2)


def test_turn_commit_is_atomic_when_failure_is_injected(database):
    """The §5.1 contract, proven by killing it mid-transaction."""
    session = sessions.create(database)

    with pytest.raises(Crash):
        commit(database, session, after_turn_inserts=crash_now)

    unchanged = sessions.get(database, session.session_id)
    assert sessions.list_turns(database, session.session_id) == []
    assert (unchanged.turn_count, unchanged.version) == (0, session.version)
    assert unchanged.latest_committed_turn_id is None
    assert events.list_events(database) == []
    assert sessions.list_jobs(database) == []


def test_a_crashed_commit_does_not_poison_the_next_one(database):
    session = sessions.create(database)
    with pytest.raises(Crash):
        commit(database, session, after_turn_inserts=crash_now)

    recovered = commit(database, session, "after the crash", "still fine")

    assert [turn.seq for turn in sessions.list_turns(database, session.session_id)] == [1, 2]
    assert recovered.session.turn_count == 1
    assert len(events.list_events(database)) == 1


def test_a_stale_expected_version_is_rejected_without_appending(database):
    session = sessions.create(database)
    commit(database, session, "first", "1")

    with pytest.raises(sessions.VersionConflict):
        commit(database, session, "second", "2")  # `session` holds the pre-commit version

    assert len(sessions.list_turns(database, session.session_id)) == 2
    assert sessions.get(database, session.session_id).turn_count == 1
    assert len(events.list_events(database)) == 1


def test_a_version_conflict_is_not_retried_below_the_generation_boundary(database):
    """A racing writer must surface, not be absorbed by a retry.

    Retrying only the write would append an assistant response after turns
    that did not exist when that response was generated. Contrast
    ``tests/store/test_tasks.py``, where a transition carries no generated
    payload and one bounded retry is correct.
    """
    session = sessions.create(database)
    attempts = 0

    def bump_version_inside_transaction(connection: sqlite3.Connection) -> None:
        nonlocal attempts
        attempts += 1
        connection.execute(
            "UPDATE sessions SET version = version + 1 WHERE session_id = ?",
            (session.session_id,),
        )

    with pytest.raises(sessions.VersionConflict):
        commit(database, session, after_turn_inserts=bump_version_inside_transaction)

    assert attempts == 1
    assert sessions.list_turns(database, session.session_id) == []
    assert events.list_events(database) == []


def test_the_committed_event_records_injected_memory_ids_but_no_content(database):
    session = sessions.create(database)

    commit(database, session, "recall", "recalled", injected_memory_ids=["mem_1", "mem_2"])

    (event,) = events.list_events(database)
    assert event.payload["injected_memory_ids"] == ["mem_1", "mem_2"]
    assert "content" not in event.payload


def test_get_turn_pair_validates_role_and_adjacency(database):
    session = sessions.create(database)
    first = commit(database, session, "q1", "a1")
    second = commit(database, first.session, "q2", "a2")

    user, assistant = sessions.get_turn_pair(
        database,
        session_id=session.session_id,
        user_turn_id=second.user_turn.turn_id,
        assistant_turn_id=second.assistant_turn.turn_id,
    )
    assert (user.role, assistant.role) == ("user", "assistant")
    assert assistant.seq == user.seq + 1

    for bad in (
        (second.assistant_turn.turn_id, second.user_turn.turn_id),  # reversed
        (first.user_turn.turn_id, second.assistant_turn.turn_id),  # non-adjacent
    ):
        with pytest.raises(ValueError, match="committed pair"):
            sessions.get_turn_pair(
                database,
                session_id=session.session_id,
                user_turn_id=bad[0],
                assistant_turn_id=bad[1],
            )


@pytest.mark.parametrize("partition", ["personal", "work"])
def test_partition_is_operator_set_and_audited(database, partition, trace_id):
    session = sessions.create(database)

    updated = sessions.set_partition(database, session.session_id, partition, trace_id=trace_id)

    assert updated.partition == partition
    assert sessions.partition_of(database, session.session_id) == partition
    (event,) = [e for e in events.list_events(database) if e.type == "session_partition_set"]
    assert event.payload == {"partition": partition, "previous_partition": "personal"}


def test_an_unknown_partition_is_refused_and_the_default_is_conservative(database, trace_id):
    """Never widen scope because a lookup missed or an input was garbage."""
    with pytest.raises(ValueError, match="unknown partition"):
        sessions.create(database, partition="secret")

    session = sessions.create(database)
    with pytest.raises(ValueError, match="unknown partition"):
        sessions.set_partition(database, session.session_id, "secret", trace_id=trace_id)

    assert sessions.get(database, session.session_id).partition == "personal"
    assert sessions.partition_of(database, None) == "personal"
    assert sessions.partition_of(database, "sess_missing") == "personal"


def test_most_recent_returns_nothing_before_any_session_exists(database):
    assert sessions.most_recent(database) is None


def test_most_recent_follows_activity_not_creation_order(database):
    """A resumed conversation is the one last spoken in, not the one last opened."""
    first = sessions.create(database)
    second = sessions.create(database)

    assert sessions.most_recent(database).session_id == second.session_id

    # Committing a turn touches last_active_at, which must move the older
    # session back to the front — otherwise resuming picks an abandoned shell.
    commit(database, first)

    assert sessions.most_recent(database).session_id == first.session_id


def test_creating_a_task_makes_its_session_the_one_to_resume(database, trace_id):
    """Task sessions commit no turns, so task creation is their only activity signal.

    Without this the resume order is really creation order, and a briefly
    opened shell outranks a conversation that has been worked in all day.
    """
    worked_in = sessions.create(database)
    opened_later = sessions.create(database)
    assert sessions.most_recent(database).session_id == opened_later.session_id

    tasks.create(
        database,
        goal="Where should I eat in Barcelona",
        budgets=AgentSettings().budget_snapshot(),
        session_id=worked_in.session_id,
        trace_id=trace_id,
        enqueue=False,
    )

    assert sessions.most_recent(database).session_id == worked_in.session_id
    # Activity is not a transcript edit: the optimistic lock guarding turn
    # commit (§5.1) must not move, or an in-flight chat generation loses its race.
    assert sessions.get(database, worked_in.session_id).version == worked_in.version


def test_recent_lists_activity_first_with_a_derived_title(database, trace_id):
    """Session discovery for multi-device resume (BUILD_SPEC_MOBILE §5.2).

    One call has to answer all of it: newest-first by activity, a title from
    the summary when one exists and the opening user turn when it does not,
    and never a session from another partition — §6.4 makes crossing one an
    operator act, and this listing is reachable with a companion credential.
    """
    empty = sessions.create(database)
    from_turn = sessions.create(database)
    commit(database, from_turn, "where should I eat in Barcelona", "here are three")
    summarized = sessions.create(database)
    commit(database, summarized, "plan the week", "planned")
    summaries.insert(
        database,
        session_id=summarized.session_id,
        turns=sessions.list_turns(database, summarized.session_id),
        content="Weekly planning",
        trace_id=trace_id,
    )
    work = sessions.create(database, partition="work")
    commit(database, work, "quarterly numbers", "attached")

    listed = sessions.recent(database)

    # Activity order, and the work session is absent rather than last.
    assert [entry.session_id for entry in listed] == [
        summarized.session_id,
        from_turn.session_id,
        empty.session_id,
    ]
    titles = {entry.session_id: entry.title for entry in listed}
    assert titles[summarized.session_id] == "Weekly planning"
    assert titles[from_turn.session_id] == "where should I eat in Barcelona"
    assert titles[empty.session_id] == ""
    assert [entry.session_id for entry in sessions.recent(database, partition="work")] == [
        work.session_id
    ]

    # A long opening turn is truncated, and the limit is honoured.
    long_open = sessions.create(database)
    commit(database, long_open, "x" * 200, "noted")
    assert sessions.recent(database, limit=1)[0].title == "x" * 80


def test_most_recent_is_scoped_to_one_partition(database, trace_id):
    """Resuming must never carry a work conversation into a personal one."""
    personal = sessions.create(database, partition="personal")
    work = sessions.create(database, partition="work")

    # The default is the conservative partition, not "whatever was newest".
    assert sessions.most_recent(database).session_id == personal.session_id
    assert sessions.most_recent(database, partition="personal").session_id == personal.session_id
    assert sessions.most_recent(database, partition="work").session_id == work.session_id

    with pytest.raises(ValueError, match="unknown partition"):
        sessions.most_recent(database, partition="secret")
