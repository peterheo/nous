"""The restore drill.

> A backup that has never been restored is still an assumption.

So this tests restore, not backup creation. The drill is one long sequence
on purpose: its value is the ordering, and splitting it into fragments would
make each piece prove less than the whole.
"""

from __future__ import annotations

import shutil
from contextlib import closing

import pytest

from harness.config import AgentSettings, MemorySettings
from harness.memory import retrieval
from harness.store import db, memories, sessions, tasks

TRACE = "trace_restore"
BUDGETS = AgentSettings().budget_snapshot()


def snapshot(source: db.Database, destination):
    """Take a consistent copy the way an operator backup does.

    ``VACUUM INTO`` is used rather than a file copy because WAL mode means
    the main file alone is not the whole database — copying it while writes
    are in flight is exactly how a backup silently loses the last minutes.
    """
    with closing(source.connect()) as connection:
        connection.execute("VACUUM INTO ?", (str(destination),))
    return db.Database(destination)


def seed(database):
    session = sessions.create(database)
    sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="Project Alpha uses Postgres",
        assistant_content="Noted.",
        trace_id=TRACE,
    )
    memories.write_candidate(
        database,
        subject_key="project.alpha.database",
        value="Project Alpha uses Postgres",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="Project Alpha uses Postgres",
        source_event_id=None,
        session_id=None,
        trace_id=TRACE,
    )
    task = tasks.create(database, goal="Finish the review", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    return session, task


async def test_the_full_restore_drill(database, tmp_path, fake_llm):
    """Write, snapshot, mutate, restore elsewhere, verify integrity, boot,
    retrieve, and resume the pending task."""
    session, task = seed(database)
    for memory in memories.list_current(database):
        memories.write_embedding(
            database,
            memory_id=memory.memory_id,
            embedding=await fake_llm.embed(memory.value),
            dimension=8,
        )

    restored_path = tmp_path / "restored.db"
    restored = snapshot(database, restored_path)

    # Mutate the live database after the snapshot. None of this may appear
    # in the restored copy.
    memories.write_candidate(
        database,
        subject_key="project.alpha.database",
        value="Project Alpha moved to MySQL",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="Project Alpha moved to MySQL",
        source_event_id=None,
        session_id=None,
        trace_id=TRACE,
    )
    tasks.cancel(database, task.task_id, trace_id=TRACE)

    # 1. Integrity.
    with closing(restored.connect()) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

    # 2. The snapshot holds what it held at snapshot time, not now.
    assert [m.value for m in memories.list_current(restored)] == ["Project Alpha uses Postgres"]
    assert memories.list_current(database)[0].value == "Project Alpha moved to MySQL"

    # 3. Boot the harness against the restored copy and retrieve from it.
    db.initialize(restored, vector_dimension=8)
    results = await retrieval.search(
        restored,
        fake_llm,
        queries=["What database does Project Alpha use?"],
        settings=MemorySettings(),
        token_budget=4000,
    )
    assert [scored.memory.value for scored in results] == ["Project Alpha uses Postgres"]

    # 4. The transcript survived.
    assert len(sessions.list_turns(restored, session.session_id)) == 2

    # 5. The pending task resumes rather than being stranded or restarted.
    recovered = tasks.get(restored, task.task_id)
    assert recovered.status == "planning"
    resumed = tasks.transition(restored, task.task_id, "running", trace_id=TRACE)
    assert resumed.status == "running"


def test_a_snapshot_is_unaffected_by_later_writes_to_the_live_database(database, tmp_path):
    """WAL mode makes this a real question rather than a theoretical one."""
    seed(database)
    restored = snapshot(database, tmp_path / "restored.db")
    before = len(memories.list_current(restored))

    for index in range(5):
        memories.write_candidate(
            database,
            subject_key=f"later.fact.{index}",
            value=f"Later fact {index}",
            memory_type="semantic",
            source_type="user_statement",
            confidence="explicit",
            source_span=f"Later fact {index}",
            source_event_id=None,
            session_id=None,
            trace_id=TRACE,
        )

    assert len(memories.list_current(restored)) == before
    assert len(memories.list_current(database)) == before + 5


def test_restoring_over_an_existing_file_is_refused_rather_than_merging(database, tmp_path):
    """Half a restore is worse than none: two databases' rows in one file
    would pass integrity_check and be wrong."""
    seed(database)
    destination = tmp_path / "restored.db"
    snapshot(database, destination)

    with pytest.raises(Exception):  # noqa: B017 - sqlite's own guard, message varies
        snapshot(database, destination)


def test_a_restored_database_still_accepts_migrations(database, tmp_path):
    """An older backup must be able to move forward, or restoring one after
    a schema change would be a dead end."""
    seed(database)
    restored = snapshot(database, tmp_path / "restored.db")

    db.initialize(restored, vector_dimension=8)

    with closing(restored.connect()) as connection:
        applied = [
            row["version"]
            for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
    assert applied == sorted(applied)
    assert len(applied) >= 16


def test_the_restored_copy_is_independent_of_the_source_file(database, tmp_path):
    """Writing to the restore must not reach back into production."""
    seed(database)
    restored = snapshot(database, tmp_path / "restored.db")

    tasks.create(restored, goal="Only in the restore", budgets=BUDGETS, trace_id=TRACE)

    assert [task.goal for task in tasks.list_all(restored) if "restore" in task.goal]
    assert not [task.goal for task in tasks.list_all(database) if "restore" in task.goal]


def test_a_truncated_backup_file_is_detected_by_integrity_check(database, tmp_path):
    """The drill has to be able to fail. A corrupt file that reported "ok"
    would make the whole exercise theatre."""
    seed(database)
    destination = tmp_path / "restored.db"
    snapshot(database, destination)

    data = destination.read_bytes()
    destination.write_bytes(data[: len(data) // 2])

    with pytest.raises(Exception):  # noqa: B017 - sqlite reports corruption variously
        with closing(db.Database(destination).connect()) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_a_backup_of_an_empty_database_restores_to_an_empty_database(tmp_path):
    """The degenerate case still has to work: a fresh deployment's first
    backup is of an empty database."""
    source = db.Database(tmp_path / "empty.db")
    db.initialize(source, vector_dimension=8)

    restored = snapshot(source, tmp_path / "restored-empty.db")

    assert memories.list_current(restored) == []
    assert tasks.list_all(restored) == []
    with closing(restored.connect()) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_the_drill_is_repeatable(database, tmp_path):
    """An operator running it twice must not get a different answer the
    second time."""
    seed(database)

    first = snapshot(database, tmp_path / "first.db")
    second = snapshot(database, tmp_path / "second.db")

    assert [m.value for m in memories.list_current(first)] == [
        m.value for m in memories.list_current(second)
    ]
    assert shutil.os.path.getsize(tmp_path / "first.db") > 0
