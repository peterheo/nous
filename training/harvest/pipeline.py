"""End-to-end corrected-target harvest and offline production failure mining."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.agent.schema import validate_decision_document, validate_plan_document
from harness.config import ContextSettings
from harness.llm.client import LLMProvider
from harness.store.db import Database
from harness.tools.registry import ToolRegistry
from training.harvest.capture import CaptureResult, Processor
from training.harvest.consent import load_consents
from training.harvest.exclusions import load_exclusions, sync_memory_deletions
from training.harvest.labeling import (
    LabeledExample,
    deterministic_extraction_target,
    deterministic_relevance_target,
    deterministic_temporal_target,
    draft_with_stronger_labeler,
    label_example,
    mine_failures,
    sanitize_corrected_target,
    stronger_labeler_review_sample,
    validate_extraction_spans,
)
from training.harvest.ner import NERProvider, process_with_ner
from training.harvest.schema import validate_schema
from training.harvest.source import (
    HARVEST_FORMAT_VERSION,
    SourcedInput,
    SourceReport,
    source_opt_in_inputs,
)
from training.harvest.writer import CorpusWriter


@dataclass(frozen=True, slots=True)
class HarvestReport:
    sourced: int
    labeled: int
    pending_labels: int
    production_failures: int
    sampled_successes: int
    written: int
    excluded: int
    dropped: dict[str, int]
    sourced_by_call_site: dict[str, int]
    written_by_call_site: dict[str, int]
    labels_by_tier: dict[str, int]
    split_counts: dict[str, int]
    excluded_by_kind: dict[str, int]


def load_label_manifest(path: str | Path) -> dict[str, dict[str, Any]]:
    labels: dict[str, dict[str, Any]] = {}
    source = Path(path)
    if not source.exists():
        return labels
    for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict) or not isinstance(value.get("id"), str):
            raise ValueError(f"{source}:{number}: label row requires an id")
        if value["id"] in labels:
            raise ValueError(f"{source}:{number}: duplicate label id {value['id']}")
        tier = value.get("tier")
        if tier not in {"deterministic", "hand_gold", "stronger_labeler"}:
            raise ValueError(f"{source}:{number}: invalid label tier")
        if tier == "hand_gold" and value.get("human_reviewed") is not True:
            raise ValueError(f"{source}:{number}: hand-gold label must be human_reviewed")
        labels[value["id"]] = value
    return labels


def _capture(source: SourcedInput) -> CaptureResult:
    return CaptureResult(True, "", source.call_site, source.messages, 0)


def _deterministic_target(source: SourcedInput, label: dict[str, Any]) -> object:
    capture = _capture(source)
    kind = label.get("kind")
    if source.call_site == "extraction":
        target = label.get("target")
        if not isinstance(target, dict) or not isinstance(target.get("memories"), list):
            raise ValueError(f"{source.example_id}: extraction label requires target.memories")
        return deterministic_extraction_target(capture, target["memories"])
    if source.call_site == "relevance" and kind == "single_supplier":
        supplier = label.get("supplier_id")
        if supplier is not None and not isinstance(supplier, str):
            raise ValueError(f"{source.example_id}: invalid supplier_id")
        return deterministic_relevance_target(capture, supplier)
    if source.call_site == "control" and kind == "temporal":
        return deterministic_temporal_target(capture)
    if "target" not in label:
        raise ValueError(f"{source.example_id}: deterministic label requires a target")
    return label["target"]


async def _corrected_label(
    source: SourcedInput,
    label: dict[str, Any],
    *,
    stronger_llm: LLMProvider | None,
    stronger_model: str | None,
    production_model: str,
    processor: Processor,
) -> LabeledExample:
    tier = label["tier"]
    behavior = str(label.get("behavior") or "schema-fidelity")
    if tier == "stronger_labeler" and "target" not in label:
        if stronger_llm is None or stronger_model is None:
            raise ValueError(f"{source.example_id}: stronger labeler is not configured")
        return await draft_with_stronger_labeler(
            _capture(source),
            llm=stronger_llm,
            labeler_model=stronger_model,
            production_model=production_model,
            schema_name=source.schema_name,
            schema=source.schema,
            example_id=source.example_id,
            category=source.call_site,
            behavior=behavior,
            source_ids=source.source_ids,
            processor=processor,
        )
    target = (
        _deterministic_target(source, label) if tier == "deterministic" else label.get("target")
    )
    if target is None:
        raise ValueError(f"{source.example_id}: corrected target is missing")
    if not (
        tier == "deterministic"
        and source.call_site == "control"
        and label.get("kind") == "temporal"
    ):
        target = sanitize_corrected_target(source.call_site, target, processor=processor)
    validate_schema(target, source.schema)
    if source.call_site == "extraction":
        validate_extraction_spans(_capture(source), target)
    elif source.call_site == "plan":
        validate_plan_document(target)
    elif source.call_site == "decision":
        validate_decision_document(target)
    return label_example(
        _capture(source),
        example_id=source.example_id,
        category=source.call_site,
        behavior=behavior,
        target=target,
        tier=tier,
        labeler_model=str(label.get("labeler_model")) if label.get("labeler_model") else None,
        production_model=production_model,
        source_ids=source.source_ids,
    )


async def _production_output(source: SourcedInput, llm: LLMProvider) -> str | None:
    try:
        target = await llm.chat_structured(
            source.messages,
            schema_name=source.schema_name,
            schema=source.schema,
        )
        validate_schema(target, source.schema)
        if source.call_site == "plan":
            validate_plan_document(target)
        elif source.call_site == "decision":
            validate_decision_document(target)
    except Exception:
        return None
    return json.dumps(target, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _write_audit_manifest(path: str | Path, records: tuple[dict[str, Any], ...]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for record in records:
        assistant = record["messages"][-1]["content"]
        rows.append(
            {
                "id": record["id"],
                "category": record["category"],
                "corpus_version": record.get("corpus_version"),
                "input_sha256": record.get("input_sha256"),
                "label_tier": record.get("label_tier", "synthetic"),
                "labeler_model": record.get("labeler_model"),
                "provenance": record["provenance"],
                "schema_name": record.get("schema_name"),
                "source_ids": record.get("source_ids", {}),
                "split": record["split"],
                "target_sha256": hashlib.sha256(assistant.encode()).hexdigest(),
            }
        )
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_text(
        "".join(json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )
    temporary.replace(target)


async def harvest_current_database(
    *,
    database: Database,
    session_ids: list[str],
    settings: ContextSettings,
    registry: ToolRegistry,
    ner: NERProvider,
    labels_path: str | Path,
    output_path: str | Path,
    audit_path: str | Path,
    consents_path: str | Path,
    exclusions_path: str | Path,
    production_llm: LLMProvider,
    production_model: str,
    stronger_llm: LLMProvider | None = None,
    stronger_model: str | None = None,
    successful_sample_percent: int = 10,
    require_ner: bool = True,
    allow_pending_labels: bool = False,
) -> HarvestReport:
    """Run sourcing, corrected labeling, failure mining, and publication."""
    sync_memory_deletions(database, exclusions_path)
    exclusions = load_exclusions(exclusions_path)
    allowed_sessions = [value for value in session_ids if value not in exclusions.session_ids]
    excluded = len(session_ids) - len(allowed_sessions)
    excluded_by_kind = {
        "session_id": excluded,
        "memory_id": 0,
        "event_id": 0,
    }

    def processor(text: str):
        return process_with_ner(text, ner, require_ner=require_ner)

    source_report: SourceReport = source_opt_in_inputs(
        database,
        allowed_sessions,
        consents=load_consents(consents_path),
        settings=settings,
        registry=registry,
        processor=processor,
    )
    eligible: list[SourcedInput] = []
    excluded_memory_ids: set[str] = set()
    excluded_event_ids: set[str] = set()
    for source in source_report.inputs:
        if exclusions.contains_any(source.queue_record()):
            encoded = json.dumps(source.source_ids, separators=(",", ":"))
            excluded_memory_ids.update(
                memory_id for memory_id in exclusions.memory_ids if memory_id in encoded
            )
            excluded_event_ids.update(
                event_id for event_id in exclusions.event_ids if event_id in encoded
            )
            continue
        eligible.append(source)
    eligible_inputs = tuple(eligible)
    excluded += len(source_report.inputs) - len(eligible_inputs)
    excluded_by_kind["memory_id"] = len(excluded_memory_ids)
    excluded_by_kind["event_id"] = len(excluded_event_ids)
    source_report = SourceReport(eligible_inputs, source_report.dropped)
    labels = load_label_manifest(labels_path)
    labeled: list[LabeledExample] = []
    reviewed: dict[str, bool] = {}
    pending = 0
    for source in source_report.inputs:
        label = labels.get(source.example_id)
        if label is None:
            pending += 1
            continue
        if label.get("input_sha256") != source.input_sha256:
            raise ValueError(
                f"{source.example_id}: corrected label is stale for the current rebuilt input"
            )
        corrected = await _corrected_label(
            source,
            label,
            stronger_llm=stronger_llm,
            stronger_model=stronger_model,
            production_model=production_model,
            processor=processor,
        )
        corrected.record["schema_name"] = source.schema_name
        corrected.record["corpus_version"] = HARVEST_FORMAT_VERSION
        corrected.record["input_sha256"] = source.input_sha256
        labeled.append(corrected)
        reviewed[source.example_id] = label.get("human_reviewed") is True
    if pending and not allow_pending_labels:
        raise ValueError(
            f"{pending} current inputs do not have corrected labels; rebuild was not published"
        )

    required_review = stronger_labeler_review_sample(labeled)
    missing_review = {
        str(example.record["id"])
        for example in required_review
        if not reviewed.get(str(example.record["id"]), False)
    }
    if missing_review:
        raise ValueError(
            "stronger-labeler human review is required for: " + ", ".join(sorted(missing_review))
        )

    production_outputs: dict[str, str | None] = {}
    source_by_id = {source.example_id: source for source in source_report.inputs}
    for example in labeled:
        example_id = str(example.record["id"])
        production_outputs[example_id] = await _production_output(
            source_by_id[example_id],
            production_llm,
        )
    mined = mine_failures(
        labeled,
        production_outputs,
        successful_sample_percent=successful_sample_percent,
    )
    writer = CorpusWriter(exclusions=exclusions)
    dropped = dict(source_report.dropped)
    for example in mined.examples:
        result = writer.add(example.record, provenance="harvested")
        if not result.kept:
            dropped[result.reason] = dropped.get(result.reason, 0) + 1
            if result.reason == "excluded":
                excluded += 1
    writer.write(output_path)
    _write_audit_manifest(audit_path, writer.records)
    sourced_by_call_site: dict[str, int] = {}
    for source in source_report.inputs:
        sourced_by_call_site[source.call_site] = sourced_by_call_site.get(source.call_site, 0) + 1
    written_by_call_site: dict[str, int] = {}
    labels_by_tier: dict[str, int] = {}
    split_counts: dict[str, int] = {}
    for record in writer.records:
        category = str(record["category"])
        tier = str(record.get("label_tier", "unknown"))
        split = str(record["split"])
        written_by_call_site[category] = written_by_call_site.get(category, 0) + 1
        labels_by_tier[tier] = labels_by_tier.get(tier, 0) + 1
        split_counts[split] = split_counts.get(split, 0) + 1
    return HarvestReport(
        sourced=len(source_report.inputs),
        labeled=len(labeled),
        pending_labels=pending,
        production_failures=mined.failures,
        sampled_successes=mined.sampled_successes,
        written=len(writer.records),
        excluded=excluded,
        dropped=dropped,
        sourced_by_call_site=sourced_by_call_site,
        written_by_call_site=written_by_call_site,
        labels_by_tier=labels_by_tier,
        split_counts=split_counts,
        excluded_by_kind=excluded_by_kind,
    )
