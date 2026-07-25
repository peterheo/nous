from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from harness.api.app import CONTROL_SCHEMA
from harness.config import ContextSettings
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory.extraction import EXTRACTION_SCHEMA
from harness.store import db, events, sessions
from harness.store.db import transaction
from training.harvest.capture import capture_control, capture_extraction, capture_relevance
from training.harvest.consent import set_consent
from training.harvest.exclusions import (
    ExclusionSet,
    append_exclusion,
    load_exclusions,
    sync_memory_deletions,
)
from training.harvest.labeling import (
    deterministic_extraction_target,
    deterministic_relevance_target,
    deterministic_temporal_target,
    draft_with_stronger_labeler,
    label_example,
    mine_failures,
)
from training.harvest.ner import EntitySpan, abstract_entities_hardened, process_with_ner
from training.harvest.rebuild import rebuild_extraction_corpus
from training.harvest.writer import CorpusWriter


def _control_record(id_: str = "example-1") -> dict:
    capture = capture_control(settings=ContextSettings(), current_request="What is 2 + 2?")
    return label_example(
        capture,
        example_id=id_,
        category="control",
        behavior="schema-fidelity",
        target={"action": "respond", "response": "4"},
        tier="deterministic",
    ).record


def test_exclusion_store_contains_only_ids_and_syncs_deletion_events(tmp_path):
    path = tmp_path / "exclusions.jsonl"
    assert append_exclusion(path, session_id="sess_1", reason="operator_request")
    assert not append_exclusion(path, session_id="sess_1", reason="operator_request")
    record = json.loads(path.read_text().splitlines()[0])
    assert set(record) == {"session_id", "reason", "excluded_at"}

    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    with transaction(database) as connection:
        event = events.append(
            connection,
            trace_id="trace_1",
            session_id="sess_2",
            event_type="memory_deleted",
            payload={"memory_id": "mem_1", "subject_key": "private.content"},
        )
    assert sync_memory_deletions(database, path) == 1
    loaded = load_exclusions(path)
    assert loaded.session_ids == {"sess_1"}
    assert loaded.memory_ids == {"mem_1"}
    assert event.event_id in loaded.event_ids
    assert "private.content" not in path.read_text()


def test_writer_enforces_exclusion_schema_secret_dedup_provenance_and_split():
    excluded = _control_record("excluded")
    excluded["source_ids"] = {"session_id": "sess_blocked"}
    writer = CorpusWriter(exclusions=ExclusionSet(session_ids=frozenset({"sess_blocked"})))
    assert writer.add(excluded, provenance="harvested").reason == "excluded"
    embedded = _control_record("embedded")
    embedded["messages"][1]["content"] = "context source_id=sess_blocked"
    assert writer.add(embedded, provenance="harvested").reason == "excluded"

    invalid = _control_record("invalid")
    invalid["messages"][-1]["content"] = '{"action":"invalid"}'
    assert writer.add(invalid, provenance="synthetic").reason.startswith("schema:")

    secret = _control_record("secret")
    secret["messages"][1]["content"] = "Use AKIA1234567890ABCDEF"
    assert writer.add(secret, provenance="synthetic").reason.startswith("secret:")

    kept = writer.add(_control_record(), provenance="synthetic")
    assert kept.kept
    assert kept.record["provenance"] == "synthetic"
    assert kept.record["split"] in {"train", "validation"}
    duplicate = writer.add(_control_record("another-id"), provenance="synthetic")
    assert duplicate.reason == "near_duplicate"


def test_deterministic_labels_use_abstracted_input_and_failure_never_becomes_target():
    capture = capture_extraction("I work with Maria Gomez.")
    target = deterministic_extraction_target(
        capture,
        [
            {
                "subject_key": "relationship.colleague",
                "value": "Maria Gomez",
                "type": "semantic",
                "confidence": "explicit",
                "source_span": "Maria Gomez",
                "evidence_kind": "statement",
                "sensitivity": "personal",
            }
        ],
    )
    assert target["memories"][0]["source_span"] == "<NAME>"
    assert "<NAME>" in capture.messages[-1]["content"]
    labeled = label_example(
        capture,
        example_id="failure-1",
        category="extraction",
        behavior="schema-fidelity",
        target=target,
        tier="deterministic",
    )
    production_failure = '{"memories":[]}'
    mined = mine_failures([labeled], {"failure-1": production_failure})
    assert mined.failures == 1
    assert mined.examples[0].record["messages"][-1]["content"] != production_failure


def test_deterministic_relevance_single_supplier():
    capture = capture_relevance(
        ["Where do I work?"],
        [
            {
                "memory_id": "mem_1",
                "subject_key": "profile.employer",
                "value": "Northwind Labs",
                "trust_tier": "user",
                "provenance": "user_stated",
            }
        ],
    )
    assert deterministic_relevance_target(capture, "mem_1") == {"relevant_memory_ids": ["mem_1"]}


def test_deterministic_temporal_label_comes_from_captured_grounding(monkeypatch):
    from harness.temporal import grounding_block

    monkeypatch.setattr(
        "training.harvest.capture.grounding_block",
        lambda: grounding_block(now=datetime(2026, 7, 23, 16, tzinfo=UTC)),
    )
    capture = capture_control(
        settings=ContextSettings(),
        current_request="What's the date next Tuesday?",
    )
    assert deterministic_temporal_target(capture) == {
        "action": "respond",
        "response": "Next Tuesday is July 28, 2026.",
    }


async def test_stronger_labeler_is_distinct_and_schema_gated():
    capture = capture_control(settings=ContextSettings(), current_request="What is 2 + 2?")
    fake = FakeLLM()
    fake.queue_structured("control", {"action": "respond", "response": "4"})
    labeled = await draft_with_stronger_labeler(
        capture,
        llm=fake,
        labeler_model="larger-local",
        production_model="served-small",
        schema_name="control",
        schema=CONTROL_SCHEMA,
        example_id="stronger-1",
        category="control",
        behavior="schema-fidelity",
    )
    assert labeled.tier == "stronger_labeler"
    assert labeled.record["labeler_model"] == "larger-local"


async def test_stronger_extraction_label_rejects_non_verbatim_final_span():
    capture = capture_extraction("I work with Maria Gomez.")
    fake = FakeLLM()
    fake.queue_structured(
        "extraction",
        {
            "memories": [
                {
                    "subject_key": "relationship.colleague",
                    "value": "<NAME>",
                    "type": "semantic",
                    "confidence": "explicit",
                    "source_span": "not in the input",
                    "evidence_kind": "statement",
                    "sensitivity": "personal",
                }
            ]
        },
    )
    with pytest.raises(ValueError, match="verbatim"):
        await draft_with_stronger_labeler(
            capture,
            llm=fake,
            labeler_model="larger-local",
            production_model="served-small",
            schema_name="extraction",
            schema=EXTRACTION_SCHEMA,
            example_id="stronger-extraction-1",
            category="extraction",
            behavior="schema-fidelity",
        )


class _NER:
    def entities(self, text: str) -> list[EntitySpan]:
        start = text.index("zephyr")
        return [EntitySpan(start, start + len("zephyr"), "zephyr", "IDENTIFIER")]


class _BrokenNER:
    def entities(self, text: str) -> list[EntitySpan]:
        raise RuntimeError("offline")


class _NoopNER:
    def entities(self, text: str) -> list[EntitySpan]:
        return []


def test_ner_only_adds_to_floor_and_downtime_falls_back(caplog):
    text = "My project codename is zephyr and I met Maria Gomez."
    floor, floor_count = abstract_entities_hardened(text, _BrokenNER())
    hardened, count = abstract_entities_hardened(text, _NER())
    assert floor == "My project codename is zephyr and I met <NAME>."
    assert "<NAME>" in hardened
    assert "<ID>" in hardened
    assert count >= floor_count + 1
    assert "using deterministic floor" in caplog.text
    outcome = process_with_ner(text, _NER())
    assert outcome.kept and "zephyr" not in outcome.content


def test_rebuild_reads_current_db_and_applies_session_exclusion(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    session = sessions.create(database)
    sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="I work with Maria Gomez.",
        assistant_content="Noted.",
        trace_id=new_id("trace"),
    )
    labels = tmp_path / "labels.jsonl"
    labels.write_text(
        json.dumps(
            {
                "session_id": session.session_id,
                "seq": 1,
                "target": {
                    "memories": [
                        {
                            "subject_key": "relationship.colleague",
                            "value": "Maria Gomez",
                            "type": "semantic",
                            "confidence": "explicit",
                            "source_span": "Maria Gomez",
                            "evidence_kind": "statement",
                            "sensitivity": "personal",
                        }
                    ]
                },
            }
        )
        + "\n"
    )
    exclusions = tmp_path / "exclusions.jsonl"
    consents = tmp_path / "consents.jsonl"
    set_consent(consents, session_id=session.session_id, opted_in=True)
    output = tmp_path / "corpus.jsonl"
    report = rebuild_extraction_corpus(
        database=database,
        session_ids=[session.session_id],
        labels_path=labels,
        output_path=output,
        consents_path=consents,
        exclusions_path=exclusions,
        ner_client=_NoopNER(),
    )
    assert report.written == 1
    assert "Maria Gomez" not in output.read_text()

    append_exclusion(exclusions, session_id=session.session_id, reason="user_request")
    report = rebuild_extraction_corpus(
        database=database,
        session_ids=[session.session_id],
        labels_path=labels,
        output_path=output,
        consents_path=consents,
        exclusions_path=exclusions,
        ner_client=_NoopNER(),
    )
    assert report.excluded == 1
    assert output.read_text() == ""
