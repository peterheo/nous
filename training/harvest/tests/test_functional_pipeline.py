from __future__ import annotations

import json

import pytest

from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.api.app import CONTROL_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory.extraction import EXTRACTION_SCHEMA_NAME
from harness.store import db, memories, sessions, tasks
from harness.tools.builtin import build_registry
from training.harvest.consent import load_consents, set_consent
from training.harvest.ner import EntitySpan, NERUnavailableError, process_with_ner
from training.harvest.pipeline import harvest_current_database
from training.harvest.source import source_opt_in_inputs, write_label_queue
from training.train_adapter import load_shape_dataset


class _NoopNER:
    def entities(self, text: str) -> list[EntitySpan]:
        return []


class _OfflineNER:
    def entities(self, text: str) -> list[EntitySpan]:
        raise ConnectionError("offline")


@pytest.fixture
def seeded_database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    session = sessions.create(database)
    commit = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="I work at Northwind Labs.",
        assistant_content="Noted.",
        trace_id=new_id("trace"),
    )
    result = memories.write_candidate(
        database,
        subject_key="profile.employer",
        value="Northwind Labs",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="Northwind Labs",
        source_event_id=commit.event_id,
        trace_id=new_id("trace"),
        session_id=session.session_id,
    )
    task = tasks.create(
        database,
        goal="Draft a short workplace note.",
        budgets=AgentSettings().budget_snapshot(),
        session_id=session.session_id,
        trace_id=new_id("trace"),
        enqueue=False,
    )
    consents = tmp_path / "consents.jsonl"
    set_consent(consents, session_id=session.session_id, opted_in=True)
    return database, session.session_id, result.memory.memory_id, task.task_id, consents


def test_source_queue_covers_every_call_site_and_contains_only_abstracted_content(
    seeded_database, tmp_path
):
    database, session_id, _memory_id, _task_id, consents = seeded_database
    report = source_opt_in_inputs(
        database,
        [session_id],
        consents=load_consents(consents),
        settings=ContextSettings(),
        registry=build_registry(write_file_max_bytes=262144),
        processor=lambda text: process_with_ner(text, _NoopNER(), require_ner=True),
    )
    assert {item.call_site for item in report.inputs} == {
        "extraction",
        "relevance",
        "control",
        "plan",
        "decision",
    }
    queue = tmp_path / "queue.jsonl"
    write_label_queue(str(queue), report)
    content = queue.read_text()
    assert "Northwind Labs" not in content
    assert "<NAME>" in content


async def test_end_to_end_failure_mining_publication_and_rebuild_exclusion(
    seeded_database, tmp_path
):
    database, session_id, memory_id, _task_id, consents = seeded_database
    source_report = source_opt_in_inputs(
        database,
        [session_id],
        consents=load_consents(consents),
        settings=ContextSettings(),
        registry=build_registry(write_file_max_bytes=262144),
        processor=lambda text: process_with_ner(text, _NoopNER(), require_ner=True),
    )
    labels = []
    for source in source_report.inputs:
        if source.call_site == "extraction":
            label = {
                "id": source.example_id,
                "tier": "deterministic",
                "target": {
                    "memories": [
                        {
                            "subject_key": "profile.employer",
                            "value": "<NAME>",
                            "type": "semantic",
                            "confidence": "explicit",
                            "source_span": "<NAME>",
                            "evidence_kind": "statement",
                            "sensitivity": "personal",
                        }
                    ]
                },
            }
        elif source.call_site == "relevance":
            label = {
                "id": source.example_id,
                "tier": "deterministic",
                "kind": "single_supplier",
                "supplier_id": None,
            }
        elif source.call_site == "control":
            label = {
                "id": source.example_id,
                "tier": "hand_gold",
                "human_reviewed": True,
                "target": {"action": "respond", "response": "Northwind Labs noted."},
            }
        elif source.call_site == "plan":
            label = {
                "id": source.example_id,
                "tier": "hand_gold",
                "human_reviewed": True,
                "target": {
                    "steps": [
                        {
                            "description": "Draft the requested note.",
                            "tools": [],
                            "completion_criteria": [
                                {"text": "The note is complete.", "verification": "asserted"}
                            ],
                        }
                    ]
                },
            }
        else:
            label = {
                "id": source.example_id,
                "tier": "hand_gold",
                "human_reviewed": True,
                "target": {"decision": "ask_user", "message": "What tone should the note use?"},
            }
        label["input_sha256"] = source.input_sha256
        labels.append(label)
    labels_path = tmp_path / "labels.jsonl"
    labels_path.write_text("".join(json.dumps(row) + "\n" for row in labels))

    production = FakeLLM()
    production.add_structured(EXTRACTION_SCHEMA_NAME, {"memories": []})
    production.add_structured(
        CONTROL_SCHEMA_NAME,
        {"action": "respond", "response": "Different answer."},
    )
    production.add_structured("memory_relevance", {"relevant_memory_ids": []})
    production.add_structured(
        PLAN_SCHEMA_NAME,
        {
            "steps": [
                {
                    "description": "Ask for details.",
                    "tools": [],
                    "completion_criteria": [
                        {"text": "Details are known.", "verification": "asserted"}
                    ],
                }
            ]
        },
    )
    production.add_structured(
        DECISION_SCHEMA_NAME,
        {"decision": "fail", "message": "Different decision."},
    )
    output = tmp_path / "corpus.jsonl"
    audit = tmp_path / "audit.jsonl"
    exclusions = tmp_path / "exclusions.jsonl"
    report = await harvest_current_database(
        database=database,
        session_ids=[session_id],
        settings=ContextSettings(),
        registry=build_registry(write_file_max_bytes=262144),
        ner=_NoopNER(),
        labels_path=labels_path,
        output_path=output,
        audit_path=audit,
        consents_path=consents,
        exclusions_path=exclusions,
        production_llm=production,
        production_model="served-base",
        successful_sample_percent=100,
    )
    assert report.sourced == 5
    assert report.labeled == 5
    assert report.written == 5
    assert "Northwind Labs" not in output.read_text()
    assert "Northwind Labs" not in audit.read_text()
    assert all(
        set(row)
        == {
            "category",
            "corpus_version",
            "id",
            "input_sha256",
            "label_tier",
            "labeler_model",
            "provenance",
            "schema_name",
            "source_ids",
            "split",
            "target_sha256",
        }
        for row in map(json.loads, audit.read_text().splitlines())
    )

    memories.delete(
        database,
        memory_id,
        trace_id=new_id("trace"),
        session_id=session_id,
    )
    report = await harvest_current_database(
        database=database,
        session_ids=[session_id],
        settings=ContextSettings(),
        registry=build_registry(write_file_max_bytes=262144),
        ner=_NoopNER(),
        labels_path=labels_path,
        output_path=output,
        audit_path=audit,
        consents_path=consents,
        exclusions_path=exclusions,
        production_llm=production,
        production_model="served-base",
        successful_sample_percent=100,
    )
    assert report.excluded >= 1
    assert memory_id not in output.read_text()


def test_required_ner_fails_closed():
    with pytest.raises(NERUnavailableError):
        process_with_ner("ordinary text", _OfflineNER(), require_ner=True)


def test_training_loader_requires_writer_metadata_and_both_splits(tmp_path):
    records = []
    for id_, split in (("train-1", "train"), ("validation-1", "validation")):
        records.append(
            {
                "id": id_,
                "category": "control",
                "behavior": "schema-fidelity",
                "messages": [
                    {"role": "system", "content": "Return a control decision."},
                    {"role": "user", "content": "What is two plus two?"},
                    {
                        "role": "assistant",
                        "content": '{"action":"respond","response":"4"}',
                    },
                ],
                "provenance": "synthetic",
                "split": split,
            }
        )
    path = tmp_path / "shape_test.jsonl"
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    loaded = load_shape_dataset(tmp_path)
    assert len(loaded["train"]) == 1
    assert len(loaded["validation"]) == 1
