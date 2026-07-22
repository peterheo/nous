from __future__ import annotations

import pytest

from harness.config import AgentSettings
from harness.ids import new_id
from harness.jobs.worker import ActivityTracker, Worker
from harness.llm.fake import FakeLLM
from harness.memory.extraction import EXTRACTION_SCHEMA_NAME, extract_turn
from harness.store import db, events, jobs, memories, sessions, tasks


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    return database


def _candidate(
    subject: str,
    value: str,
    span: str,
    *,
    confidence: str = "explicit",
    evidence_kind: str = "statement",
    sensitivity: str = "personal",
) -> dict[str, str]:
    return {
        "subject_key": subject,
        "value": value,
        "type": "semantic",
        "confidence": confidence,
        "source_span": span,
        "evidence_kind": evidence_kind,
        "sensitivity": sensitivity,
    }


@pytest.mark.asyncio
async def test_task_goal_is_extracted_by_reference_as_sensitive_inference(database):
    goal = "Can you schedule my therapy session with Dr. Lee this Friday?"
    task = tasks.create(
        database,
        goal=goal,
        budgets=AgentSettings().budget_snapshot(),
        trace_id=new_id("trace"),
    )
    queued = jobs.list_all(database)
    extract = next(job for job in queued if job.kind == "extract")

    assert extract.payload["source_kind"] == "task_goal"
    assert extract.payload["task_id"] == task.task_id
    assert goal not in str(extract.payload)

    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                _candidate(
                    "health.therapy.provider",
                    "Therapy provider is Dr. Lee",
                    "my therapy session with Dr. Lee",
                    confidence="inferred",
                    evidence_kind="presupposition",
                    # The deterministic classifier must prevent this downgrade.
                    sensitivity="personal",
                )
            ]
        },
    )
    worker = Worker(
        database,
        fake,
        activity=ActivityTracker(),
        idle_seconds=0,
        max_attempts=2,
    )

    assert await worker.run_once() is True

    stored = memories.list_current(database)
    assert len(stored) == 1
    assert stored[0].source_type == "system_inference"
    assert stored[0].confidence == "inferred"
    assert stored[0].sensitivity == "sensitive"
    assert stored[0].source_event_id == extract.payload["source_event_id"]
    prompt = fake.structured_calls[0][1][-1]["content"]
    assert "[TRUSTED USER INTERACTION: task_goal]" in prompt
    assert goal in prompt


@pytest.mark.asyncio
async def test_polite_question_can_support_only_an_inferred_presupposition(database):
    user = "Can you schedule my therapy session with Dr. Lee this Friday?"
    session = sessions.create(database)
    commit = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content=user,
        assistant_content="I can help with that.",
        trace_id=new_id("trace"),
    )
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                _candidate(
                    "health.therapy.provider",
                    "Therapy provider is Dr. Lee",
                    "my therapy session with Dr. Lee",
                    confidence="inferred",
                    evidence_kind="presupposition",
                    sensitivity="sensitive",
                )
            ]
        },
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

    assert result.written == 1
    assert result.rejected_interrogative == 0


@pytest.mark.asyncio
async def test_task_reply_is_extracted_and_question_is_context_only(database):
    task = tasks.create(
        database,
        goal="Arrange an appointment",
        budgets=AgentSettings().budget_snapshot(),
        trace_id=new_id("trace"),
        enqueue=False,
    )
    task = tasks.transition(database, task.task_id, "planning", trace_id=new_id("trace"))
    tasks.transition(
        database,
        task.task_id,
        "waiting_for_user",
        trace_id=new_id("trace"),
        result="Who is your therapy provider?",
    )
    tasks.reply(
        database,
        task.task_id,
        "Dr. Patel is my therapist.",
        trace_id=new_id("trace"),
    )
    extract = next(job for job in jobs.list_all(database) if job.kind == "extract")
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                _candidate(
                    "health.therapy.provider",
                    "Therapy provider is Dr. Patel",
                    "Dr. Patel is my therapist.",
                    sensitivity="sensitive",
                )
            ]
        },
    )
    worker = Worker(
        database,
        fake,
        activity=ActivityTracker(),
        idle_seconds=0,
        max_attempts=2,
    )

    assert await worker.run_once() is True

    stored = memories.list_current(database)
    assert len(stored) == 1
    assert stored[0].source_type == "user_statement"
    assert stored[0].source_event_id == extract.payload["source_event_id"]
    prompt = fake.structured_calls[0][1][-1]["content"]
    trusted, context = prompt.split("[NON-AUTHORITATIVE CONTEXT", maxsplit=1)
    assert "Dr. Patel is my therapist." in trusted
    assert "Who is your therapy provider?" not in trusted
    assert "Who is your therapy provider?" in context


@pytest.mark.asyncio
async def test_task_reply_cannot_source_a_fact_from_the_agent_question(database):
    task = tasks.create(
        database,
        goal="Arrange an appointment",
        budgets=AgentSettings().budget_snapshot(),
        trace_id=new_id("trace"),
        enqueue=False,
    )
    task = tasks.transition(database, task.task_id, "planning", trace_id=new_id("trace"))
    tasks.transition(
        database,
        task.task_id,
        "waiting_for_user",
        trace_id=new_id("trace"),
        result="Is Dr. Patel your therapist?",
    )
    tasks.reply(database, task.task_id, "Yes, please continue.", trace_id=new_id("trace"))
    fake = FakeLLM()
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                _candidate(
                    "health.therapy.provider",
                    "Therapy provider is Dr. Patel",
                    "Dr. Patel",
                    sensitivity="sensitive",
                )
            ]
        },
    )
    worker = Worker(
        database,
        fake,
        activity=ActivityTracker(),
        idle_seconds=0,
        max_attempts=2,
    )

    assert await worker.run_once() is True
    assert memories.list_current(database) == []


def test_task_reply_event_carries_session_provenance(database):
    session = sessions.create(database)
    task = tasks.create(
        database,
        goal="Arrange an appointment",
        session_id=session.session_id,
        budgets=AgentSettings().budget_snapshot(),
        trace_id=new_id("trace"),
        enqueue=False,
    )
    task = tasks.transition(database, task.task_id, "planning", trace_id=new_id("trace"))
    tasks.transition(
        database,
        task.task_id,
        "waiting_for_user",
        trace_id=new_id("trace"),
        result="Which provider?",
    )
    tasks.reply(database, task.task_id, "Dr. Lee", trace_id=new_id("trace"))

    reply = events.latest_for_task(database, task.task_id, "user_replied")
    assert reply is not None
    assert reply.session_id == session.session_id
