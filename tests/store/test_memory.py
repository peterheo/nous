"""Memory persistence: supersession and deletion (BUILD_SPEC §5.1).

Two of the three inviolable transaction contracts, plus invariant 7 from
``tests/store/CLAUDE.md`` — trust ordering is enforced here, not at the
caller, so no writer can opt out of it.
"""

from __future__ import annotations

import pytest

from harness.store import audit, events, memories, sessions
from tests.support.crash import Crash, crash_now

# Ascending trust. `_TRUST` in the store is the authority; this mirrors it so
# the ordering claim is visible in the test rather than imported from it.
TRUST_ORDER = ["assistant_claim", "system_inference", "tool_observation", "user_statement"]


def write(database, trace_id, **kwargs):
    kwargs.setdefault("subject_key", "project.alpha.database")
    kwargs.setdefault("value", "Project Alpha uses Postgres")
    kwargs.setdefault("memory_type", "semantic")
    kwargs.setdefault("source_type", "user_statement")
    kwargs.setdefault("confidence", "explicit")
    kwargs.setdefault("source_span", "the user said so")
    kwargs.setdefault("source_event_id", None)
    kwargs.setdefault("session_id", None)
    return memories.write_candidate(database, trace_id=trace_id, **kwargs)


# --------------------------------------------------------------------------
# Writing and supersession
# --------------------------------------------------------------------------


def test_a_first_fact_is_written_and_queued_for_embedding(database, trace_id):
    result = write(database, trace_id)

    assert result.status == "written"
    assert result.memory.valid_until is None
    assert result.memory.supersedes is None
    assert result.embed_job_id is not None
    assert [event.type for event in events.list_events(database)] == ["memory_written"]
    assert [job["kind"] for job in sessions.list_jobs(database)] == ["embed"]


def test_an_identical_rewrite_is_a_duplicate_not_a_second_row(database, trace_id):
    write(database, trace_id)

    again = write(database, trace_id)

    assert again.status == "duplicate"
    assert len(memories.list_current(database)) == 1
    assert [event.type for event in events.list_events(database)] == ["memory_written"]


def test_a_changed_fact_supersedes_the_old_one(database, trace_id):
    """The §8 worked example: after "we switched from AWS to GCP", exactly
    one of the two facts is current — never both."""
    first = write(database, trace_id, value="Project Alpha runs on AWS", source_span="turn one")

    second = write(database, trace_id, value="Project Alpha runs on GCP", source_span="turn two")

    assert second.status == "superseded"
    assert second.memory.supersedes == first.memory.memory_id
    assert memories.get(database, first.memory.memory_id).valid_until is not None
    assert [memory.value for memory in memories.list_current(database)] == [
        "Project Alpha runs on GCP"
    ]
    superseded = [e for e in events.list_events(database) if e.type == "memory_superseded"]
    assert superseded[0].payload["supersedes"] == first.memory.memory_id


def test_supersession_rolls_back_whole_when_it_fails_midway(database, trace_id):
    """The failure this contract exists to prevent: the old fact closed, the
    new one missing, or both current at once."""
    first = write(database, trace_id, value="Project Alpha runs on AWS", source_span="turn one")
    event_count = len(events.list_events(database))

    with pytest.raises(Crash):
        write(
            database,
            trace_id,
            value="Project Alpha runs on GCP",
            source_span="turn two",
            after_old_update=crash_now,
        )

    assert [m.memory_id for m in memories.list_current(database)] == [first.memory.memory_id]
    assert memories.get(database, first.memory.memory_id).valid_until is None
    assert len(events.list_events(database)) == event_count


def test_a_stale_expected_current_id_refuses_the_write(database, trace_id):
    first = write(database, trace_id, value="Postgres", source_span="one")
    write(database, trace_id, value="MySQL", source_span="two")

    with pytest.raises(LookupError):
        write(
            database,
            trace_id,
            value="SQLite",
            source_span="three",
            expected_current_id=first.memory.memory_id,
        )

    assert [memory.value for memory in memories.list_current(database)] == ["MySQL"]


# --------------------------------------------------------------------------
# Provenance and trust ordering
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("existing", "incoming", "expected"),
    [
        ("user_statement", "assistant_claim", "conflict"),
        ("user_statement", "tool_observation", "conflict"),
        ("tool_observation", "system_inference", "conflict"),
        ("system_inference", "assistant_claim", "conflict"),
        ("tool_observation", "tool_observation", "superseded"),
        ("assistant_claim", "user_statement", "superseded"),
    ],
)
def test_trust_ordering_decides_whether_a_write_may_supersede(
    database, trace_id, existing, incoming, expected
):
    write(
        database,
        trace_id,
        value="first",
        source_type=existing,
        confidence="inferred",
        source_span="a",
    )

    attempt = write(
        database,
        trace_id,
        value="second",
        source_type=incoming,
        confidence="inferred",
        source_span="b",
    )

    assert attempt.status == expected
    if expected == "conflict":
        (conflict,) = [e for e in events.list_events(database) if e.type == "memory_conflict"]
        assert conflict.payload["reason"] == "higher_trust_existing"


def test_assistant_speculation_does_not_become_a_user_fact_by_being_first(database, trace_id):
    """Order does not create authority. The human statement wins on arrival,
    and the assistant claim cannot take it back afterwards."""
    write(
        database,
        trace_id,
        value="probably Postgres",
        source_type="assistant_claim",
        confidence="inferred",
        source_span="the assistant guessed",
    )

    corrected = write(database, trace_id, value="MySQL", source_span="the user said so")
    reasserted = write(
        database,
        trace_id,
        value="probably Postgres",
        source_type="assistant_claim",
        confidence="inferred",
        source_span="the assistant guessed again",
    )

    assert corrected.status == "superseded"
    assert reasserted.status == "conflict"
    assert [memory.value for memory in memories.list_current(database)] == ["MySQL"]


def test_a_pinned_memory_needs_explicit_permission_to_be_superseded(database, trace_id):
    write(database, trace_id, value="Postgres", source_span="a", pinned_by_user=True)

    blocked = write(database, trace_id, value="MySQL", source_span="b")
    assert blocked.status == "conflict"
    (conflict,) = [e for e in events.list_events(database) if e.type == "memory_conflict"]
    assert conflict.payload["reason"] == "pinned_existing"

    allowed = write(
        database, trace_id, value="MySQL", source_span="b", allow_pinned_supersession=True
    )
    assert allowed.status == "superseded"


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        (
            {"source_type": "external_document", "confidence": "explicit", "ingest_item_id": "i"},
            "confidence cannot exceed inferred",
        ),
        (
            {"source_type": "external_document", "confidence": "inferred"},
            "provenance is required",
        ),
        (
            {
                "source_type": "external_document",
                "confidence": "inferred",
                "ingest_item_id": "item_does_not_exist",
            },
            "provenance is invalid",
        ),
        ({"ingest_item_id": "item_x"}, "external provenance is invalid"),
    ],
)
def test_external_provenance_cannot_be_forged(database, trace_id, kwargs, match):
    with pytest.raises(ValueError, match=match):
        write(database, trace_id, **kwargs)

    assert memories.list_current(database) == []


# --------------------------------------------------------------------------
# Deletion
# --------------------------------------------------------------------------


def test_deletion_erases_content_from_every_index_and_every_text_column(database, trace_id):
    written = write(database, trace_id, value="a uniquely identifiable secret phrase")
    memory_id = written.memory.memory_id

    memories.delete(database, memory_id, trace_id=trace_id)

    erased = memories.get(database, memory_id)
    assert erased.tombstoned is True
    assert erased.value == ""
    assert erased.source_span is None
    assert memories.list_current(database) == []
    assert memories.search_fts(database, "uniquely") == []
    assert memories.has_embedding(database, memory_id) is False
    assert [e for e in events.list_events(database) if e.type == "memory_deleted"]
    for value in audit.text_values(database):
        assert "uniquely identifiable secret phrase" not in str(value)


def test_re_ingesting_deleted_content_stays_deleted_without_freezing_the_subject(
    database, trace_id
):
    """§8: delete, then attempt to re-ingest the original source. The
    tombstone is scoped to that content, not to the whole subject key."""
    written = write(database, trace_id, value="Postgres", source_span="the original source")
    memories.delete(database, written.memory.memory_id, trace_id=trace_id)

    replay = write(database, trace_id, value="Postgres", source_span="the original source")
    assert replay.status == "tombstoned"
    assert replay.memory is None

    different = write(database, trace_id, value="MySQL", source_span="a different source")
    assert different.status == "written"
    assert [memory.value for memory in memories.list_current(database)] == ["MySQL"]


def test_deletion_rolls_back_whole_when_it_fails_midway(database, trace_id):
    written = write(database, trace_id, value="Postgres")

    with pytest.raises(Crash):
        memories.delete(
            database, written.memory.memory_id, trace_id=trace_id, after_record_update=crash_now
        )

    intact = memories.get(database, written.memory.memory_id)
    assert intact.tombstoned is False
    assert intact.value == "Postgres"
    assert memories.search_fts(database, "Postgres") == [written.memory.memory_id]
    assert not memories.tombstone_exists(database, "project.alpha.database", "the user said so")
