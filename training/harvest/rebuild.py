"""Operator-run rebuild from current session rows and corrected extraction labels."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from harness.store.db import Database
from training.harvest.capture import capture_extraction
from training.harvest.consent import load_consents
from training.harvest.exclusions import load_exclusions, sync_memory_deletions
from training.harvest.labeling import deterministic_extraction_target, label_example
from training.harvest.ner import LocalNERClient, process_with_ner
from training.harvest.reader import read_opt_in_sessions, user_turns
from training.harvest.source import HARVEST_FORMAT_VERSION
from training.harvest.writer import CorpusWriter


@dataclass(frozen=True, slots=True)
class RebuildReport:
    read: int
    written: int
    excluded: int
    dropped: int


def _load_labels(path: str | Path) -> dict[tuple[str, int], dict]:
    labels: dict[tuple[str, int], dict] = {}
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        value = json.loads(line)
        try:
            key = (str(value["session_id"]), int(value["seq"]))
            target = value["target"]
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{path}:{number}: invalid label manifest row") from error
        if key in labels:
            raise ValueError(f"{path}:{number}: duplicate label for {key}")
        if not isinstance(target, dict) or not isinstance(target.get("memories"), list):
            raise ValueError(f"{path}:{number}: extraction target is required")
        labels[key] = value
    return labels


def rebuild_extraction_corpus(
    *,
    database: Database,
    session_ids: list[str],
    labels_path: str | Path,
    output_path: str | Path,
    consents_path: str | Path,
    exclusions_path: str | Path,
    ner_client: LocalNERClient | None = None,
    require_ner: bool = True,
) -> RebuildReport:
    """Re-read opted-in sessions from the current DB and atomically replace a corpus."""
    sync_memory_deletions(database, exclusions_path)
    exclusions = load_exclusions(exclusions_path)
    allowed_sessions = [value for value in session_ids if value not in exclusions.session_ids]
    excluded = len(session_ids) - len(allowed_sessions)
    labels = _load_labels(labels_path)
    writer = CorpusWriter(exclusions=exclusions)
    read = 0
    dropped = 0

    active_ner = ner_client or LocalNERClient()

    def processor(text: str):
        return process_with_ner(text, active_ner, require_ner=require_ner)

    for turn in user_turns(
        read_opt_in_sessions(
            database,
            allowed_sessions,
            consents=load_consents(consents_path),
        )
    ):
        read += 1
        label = labels.get((turn.session_id, turn.seq))
        if label is None:
            dropped += 1
            continue
        capture = capture_extraction(turn.content, processor=processor)
        if not capture.kept:
            dropped += 1
            continue
        target = deterministic_extraction_target(capture, label["target"]["memories"])
        labeled = label_example(
            capture,
            example_id=str(label.get("id") or f"{turn.session_id}:{turn.seq}:extraction"),
            category="extraction",
            behavior=str(label.get("behavior") or "schema-fidelity"),
            target=target,
            tier="deterministic",
            source_ids={"session_id": turn.session_id},
        )
        labeled.record["schema_name"] = "memory_extraction"
        labeled.record["corpus_version"] = HARVEST_FORMAT_VERSION
        labeled.record["input_sha256"] = hashlib.sha256(
            json.dumps(
                labeled.record["messages"][:-1],
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode()
        ).hexdigest()
        result = writer.add(labeled.record, provenance="harvested")
        if not result.kept:
            if result.reason == "excluded":
                excluded += 1
            else:
                dropped += 1
    writer.write(output_path)
    return RebuildReport(read, len(writer.records), excluded, dropped)
