from __future__ import annotations

import json

import pytest

from harness.ids import new_id
from harness.jobs.worker import ActivityTracker, Worker
from harness.llm.fake import FakeLLM
from harness.memory import secrets
from harness.memory.extraction import EXTRACTION_SCHEMA_NAME, extract_turn
from harness.store import db, events, jobs, memories, sessions


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    return database


def _commit(database, user: str, assistant: str = "ack"):
    session = sessions.create(database)
    commit = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content=user,
        assistant_content=assistant,
        trace_id=new_id("trace"),
    )
    return session, commit


def _candidate(subject: str, value: str, source_span: str | None = None) -> dict[str, str]:
    return {
        "subject_key": subject,
        "value": value,
        "type": "semantic",
        "confidence": "explicit",
        "source_span": source_span if source_span is not None else value,
        "evidence_kind": "statement",
        "sensitivity": "personal",
    }


def test_supersession_is_atomic_and_updates_fts(database):
    first = memories.write_candidate(
        database,
        subject_key="profile.city",
        value="Lives in Boston",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="I live in Boston",
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
    )
    assert first.status == "written"
    assert memories.write_embedding(database, first.memory.memory_id, [0.0] * 768, dimension=768)

    def crash_after_old_update(_connection):
        raise RuntimeError("injected supersession crash")

    with pytest.raises(RuntimeError, match="injected supersession crash"):
        memories.write_candidate(
            database,
            subject_key="profile.city",
            value="Lives in New York",
            memory_type="semantic",
            source_type="user_statement",
            confidence="explicit",
            source_span="I moved to New York",
            source_event_id=None,
            trace_id=new_id("trace"),
            session_id=None,
            after_old_update=crash_after_old_update,
        )

    current = memories.list_current(database)
    assert [(memory.memory_id, memory.value) for memory in current] == [
        (first.memory.memory_id, "Lives in Boston")
    ]
    assert memories.search_fts(database, "Boston") == [first.memory.memory_id]
    assert memories.search_fts(database, "New") == []
    assert [job.kind for job in jobs.list_all(database)] == ["embed"]
    assert memories.has_embedding(database, first.memory.memory_id)

    second = memories.write_candidate(
        database,
        subject_key="profile.city",
        value="Lives in New York",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="I moved to New York",
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
    )
    old = memories.get(database, first.memory.memory_id)
    assert second.status == "superseded"
    assert second.memory.supersedes == first.memory.memory_id
    assert old.valid_until is not None
    assert memories.search_fts(database, "New") == [second.memory.memory_id]
    assert not memories.has_embedding(database, first.memory.memory_id)


@pytest.mark.asyncio
async def test_non_verbatim_source_span_is_rejected(database):
    session, commit = _commit(database, "My favorite color is blue")
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {"memories": [_candidate("preference.color", "Blue", "favorite color is green")]},
    )

    result = await extract_turn(
        database,
        fake,
        user_turn_id=commit.user_turn.turn_id,
        assistant_turn_id=commit.assistant_turn.turn_id,
        trace_id=new_id("trace"),
        session_id=session.session_id,
        source_event_id=commit.event_id,
    )

    assert result.written == 0
    assert result.rejected_non_verbatim == 1
    assert memories.list_current(database) == []
    assert [job.kind for job in jobs.list_all(database)] == ["extract"]


SECRET_FIXTURES = [
    ("aws_access_key", "AKIAIOSFODNN7EXAMPLE"),
    ("private_key", "-----BEGIN PRIVATE KEY-----"),
    ("bearer_token", "Bearer abcdefghijklmnopqrstuvwxyz012345"),
    ("jwt", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signaturevalue"),
    ("password_assignment", "password=hunter2"),
    (
        "webhook_url",
        "https://hooks.slack.com/services/T00000000/B00000000/Ab3dE5fG7hI9jK1mN3pQ5rS7",
    ),
    ("high_entropy", "aB3$dE5&gH7*jK9@mN1#pQ4%tV6!xZ8"),
]


def test_queryless_public_url_is_not_a_high_entropy_secret_but_query_token_is():
    public_url = "https://weather.com/weather/hourbyhour/l/Falls+Church+Virginia+22046"
    query_token = "aB3dE5fG7hI9jK1mN3pQ5rS7tV9xZ1"

    assert secrets.check(public_url) is None
    match = secrets.check(f"{public_url}?canonicalCityId={query_token}")
    assert match is not None and match.pattern == "high_entropy"
    userinfo = secrets.check(f"https://{query_token}@weather.com/weather")
    assert userinfo is not None and userinfo.pattern == "high_entropy"


@pytest.mark.parametrize(
    "webhook_url",
    [
        "https://hooks.slack.com/services/T00000000/B00000000/Ab3dE5fG7hI9jK1mN3pQ5rS7",
        "https://discord.com/api/webhooks/123456789012345678/Ab3dE5fG7hI9jK1mN3pQ5rS7",
    ],
)
def test_known_webhook_urls_are_detected_explicitly(webhook_url):
    match = secrets.check(webhook_url)

    assert match is not None and match.pattern == "webhook_url"


@pytest.mark.parametrize(
    "token_path_url",
    [
        "https://example.com/hooks/Ab3dE5fG7hI9jK1mN3pQ5rS7",
        "https://example.com/auth/H4mhwOy2_11UUKfoYTUsulgazL-Akw7F63eUqTwO_C8",
        "https://example.com/k/ghp_x7Yq2mVt9zKpLbNw3RcJdA8fUgHs5eXaTiWo",
        "https://example.com/key/AIzaSyD-9tSrke72PouQMnMX-a7eZSW0jkFMBWY",
    ],
)
def test_queryless_public_url_rejects_a_high_entropy_path_segment(token_path_url):
    match = secrets.check(token_path_url)

    assert match is not None and match.pattern == "high_entropy"


@pytest.mark.parametrize(
    "public_url",
    [
        "https://weather.com/weather/hourbyhour/l/Falls+Church+Virginia+22046",
        "https://docs.python.org/3/library/urllib.parse.html",
        "https://example.com/release-notes-for-version-three",
        (
            "https://api.example.com/resources/"
            "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        ),
        # Live search results (task_308bf030): long human slugs must not read
        # as credentials just because mixed case piles up distinct characters.
        "https://www.tripadvisor.com/Restaurants-g60763-New_York_City_New_York.html",
        "https://www.tripadvisor.com/Restaurants-g34678-Tampa_Florida.html",
        "https://en.wikipedia.org/wiki/The_Hitchhikers_Guide_to_the_Galaxy_(disambiguation)",
        "https://example.com/blog/best-cheap-eats-downtown-los-angeles-2026-guide",
        "https://example.com/docs/How_to_Configure_PostgreSQL_16_Replication.html",
        "https://example.com/learn/JavaScript-Promises-An-In-Depth-Tutorial",
        "https://example.com/lists/Top10RestaurantsInNewYorkCity2026",
        "https://example.com/reviews/iPhone-17-Pro-Max-Review-and-Benchmarks",
        # task_965f661c: multiple short geo-code chunks (g57722, zfp58) are
        # statistically identical to short base64url tokens at the character
        # level; slugs win, and such tokens join the recorded blind spot below.
        "https://www.tripadvisor.com/Restaurants-g57722-zfp58-Falls_Church_Virginia.html",
        "https://www.tripadvisor.com/Hotel_Review-g57722-d1234567-Reviews-Some_Hotel_Name",
        # Accepted blind spot (with hex above): tokens whose folded entropy and
        # digit spread sit inside the human-slug envelope. Per-result redaction
        # in the tool gateway is the operative guard for anything that slips.
        "https://example.com/t/IC4QxTrel4ZAwCqDqohLW-mh65gDIisg",
        "https://example.com/s/OnO_KcTCuLWoroD--qxhFK-6JVee-23oWYoPm-E7npduuFSwOMVM",
    ],
)
def test_ordinary_queryless_public_url_paths_remain_allowed(public_url):
    assert secrets.check(public_url) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("pattern", "secret"), SECRET_FIXTURES)
async def test_all_secret_fixtures_are_rejected_without_leaking(database, pattern, secret):
    # Sentence-wrapped so the §6.4 step-0 transient-turn filter does not
    # skip extraction before the secret path is exercised; bare-secret
    # turns are covered in test_extraction_precision.py.
    session, commit = _commit(database, f"My credential value is {secret}")
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {"memories": [_candidate(f"secret.{pattern}", secret)]},
    )

    result = await extract_turn(
        database,
        fake,
        user_turn_id=commit.user_turn.turn_id,
        assistant_turn_id=commit.assistant_turn.turn_id,
        trace_id=new_id("trace"),
        session_id=session.session_id,
        source_event_id=commit.event_id,
    )

    assert result.written == 0
    assert result.rejected_secret == 1
    assert memories.list_current(database) == []
    rejected = [event for event in events.list_events(database) if event.type == "secret_rejected"]
    assert len(rejected) == 1
    assert rejected[0].payload == {"pattern": pattern}
    assert secret not in json.dumps(rejected[0].payload)


@pytest.mark.asyncio
async def test_pinned_memory_is_not_superseded(database):
    old = memories.write_candidate(
        database,
        subject_key="preference.units",
        value="Use metric",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="Always use metric",
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
        pinned_by_user=True,
    )
    session, commit = _commit(database, "Use imperial units now")
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {"memories": [_candidate("preference.units", "Use imperial", "Use imperial units now")]},
    )

    result = await extract_turn(
        database,
        fake,
        user_turn_id=commit.user_turn.turn_id,
        assistant_turn_id=commit.assistant_turn.turn_id,
        trace_id=new_id("trace"),
        session_id=session.session_id,
        source_event_id=commit.event_id,
    )

    assert result.conflicts == 1
    assert memories.get(database, old.memory.memory_id).valid_until is None
    assert [memory.value for memory in memories.list_current(database)] == ["Use metric"]
    assert (
        len([event for event in events.list_events(database) if event.type == "memory_conflict"])
        == 1
    )


def test_higher_trust_memory_is_not_superseded(database):
    old = memories.write_candidate(
        database,
        subject_key="profile.name",
        value="Name is Ada",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="My name is Ada",
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
    )

    result = memories.write_candidate(
        database,
        subject_key="profile.name",
        value="Name may be Grace",
        memory_type="semantic",
        source_type="system_inference",
        confidence="inferred",
        source_span="Name resembles Grace",
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
    )

    assert result.status == "conflict"
    assert memories.get(database, old.memory.memory_id).valid_until is None
    assert [memory.value for memory in memories.list_current(database)] == ["Name is Ada"]
    conflicts = [event for event in events.list_events(database) if event.type == "memory_conflict"]
    assert len(conflicts) == 1
    assert conflicts[0].payload["reason"] == "higher_trust_existing"


@pytest.mark.asyncio
async def test_inferred_candidate_cannot_supersede_explicit_user_fact(database):
    old = memories.write_candidate(
        database,
        subject_key="profile.name",
        value="Name is Ada",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="My name is Ada",
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
    )
    session, commit = _commit(database, "The name might be Grace")
    candidate = _candidate("profile.name", "Name may be Grace", "The name might be Grace")
    candidate["confidence"] = "inferred"
    fake = FakeLLM()
    fake.add_structured(EXTRACTION_SCHEMA_NAME, {"memories": [candidate]})

    result = await extract_turn(
        database,
        fake,
        user_turn_id=commit.user_turn.turn_id,
        assistant_turn_id=commit.assistant_turn.turn_id,
        trace_id=new_id("trace"),
        session_id=session.session_id,
        source_event_id=commit.event_id,
    )

    assert result.conflicts == 1
    assert memories.get(database, old.memory.memory_id).valid_until is None
    assert [memory.value for memory in memories.list_current(database)] == ["Name is Ada"]


@pytest.mark.asyncio
async def test_tombstoned_span_is_not_reextracted(database):
    span = "My favorite color is blue"
    memories.record_tombstone(database, "preference.color", span)
    session, commit = _commit(database, span)
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {"memories": [_candidate("preference.color", "Blue", span)]},
    )

    result = await extract_turn(
        database,
        fake,
        user_turn_id=commit.user_turn.turn_id,
        assistant_turn_id=commit.assistant_turn.turn_id,
        trace_id=new_id("trace"),
        session_id=session.session_id,
        source_event_id=commit.event_id,
    )

    assert result.rejected_tombstone == 1
    assert memories.list_current(database) == []


@pytest.mark.asyncio
async def test_extract_worker_is_idle_gated_and_enqueues_embedding(database):
    session, commit = _commit(database, "My timezone is America/New_York")
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                _candidate(
                    "profile.timezone",
                    "America/New_York",
                    "My timezone is America/New_York",
                )
            ]
        },
    )
    activity = ActivityTracker()
    worker = Worker(database, fake, activity=activity, idle_seconds=0, max_attempts=2)

    activity.chat_started()
    assert await worker.run_once() is False
    activity.chat_finished()
    assert await worker.run_once() is True

    assert [memory.value for memory in memories.list_current(database)] == ["America/New_York"]
    stored_jobs = jobs.list_all(database)
    assert [(job.kind, job.status) for job in stored_jobs] == [
        ("extract", "done"),
        ("embed", "queued"),
    ]
    assert stored_jobs[0].payload["source_event_id"] == commit.event_id
    assert stored_jobs[0].payload["session_id"] == session.session_id


@pytest.mark.asyncio
async def test_worker_retries_once_then_marks_failed_extraction_dead(database):
    _session, _commit_result = _commit(database, "Remember this")
    fake = FakeLLM()
    fake.fail_structured(EXTRACTION_SCHEMA_NAME)
    activity = ActivityTracker()
    worker = Worker(database, fake, activity=activity, idle_seconds=0, max_attempts=2)

    assert await worker.run_once() is True
    assert [(job.status, job.attempts) for job in jobs.list_all(database)] == [("queued", 1)]
    assert await worker.run_once() is True
    assert [(job.status, job.attempts) for job in jobs.list_all(database)] == [("dead", 2)]
    assert [event.type for event in events.list_events(database)][-2:] == [
        "job_failed",
        "job_dead",
    ]
