"""One validation and publication path for synthetic and harvested corpora."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Literal

from harness.agent.schema import (
    DECISION_SCHEMA,
    PLAN_SCHEMA,
    validate_decision_document,
    validate_plan_document,
)
from harness.api.app import CONTROL_SCHEMA
from harness.memory import secrets
from harness.memory.extraction import EXTRACTION_SCHEMA
from harness.memory.retrieval import _relevance_schema
from training.harvest.exclusions import (
    DEFAULT_EXCLUSIONS_PATH,
    ExclusionSet,
    load_exclusions,
)
from training.harvest.schema import parse_structured_target, validate_schema

Provenance = Literal["synthetic", "harvested"]
_STRUCTURED = {"extraction", "relevance", "control", "plan", "decision"}
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class WriteResult:
    kept: bool
    reason: str
    record: dict[str, Any] | None


def _target_schema(record: dict[str, Any], target: dict[str, Any]) -> dict[str, Any] | None:
    category = record.get("category")
    if category == "extraction":
        return EXTRACTION_SCHEMA
    if category == "control":
        return CONTROL_SCHEMA
    if category == "plan":
        return PLAN_SCHEMA
    if category == "decision":
        return DECISION_SCHEMA
    if category == "relevance":
        messages = record["messages"]
        user = next(
            message["content"] for message in reversed(messages[:-1]) if message["role"] == "user"
        )
        payload = json.loads(user)
        ids = [str(candidate["memory_id"]) for candidate in payload["candidates"]]
        return _relevance_schema(ids)
    return None


def validate_training_record(record: dict[str, Any]) -> None:
    messages = record.get("messages")
    if not isinstance(messages, list) or len(messages) < 2:
        raise ValueError("messages must contain input and assistant target")
    for message in messages:
        if (
            not isinstance(message, dict)
            or set(message) != {"role", "content"}
            or message["role"] not in {"system", "user", "assistant"}
            or not isinstance(message["content"], str)
        ):
            raise ValueError("invalid message")
    if messages[-1]["role"] != "assistant":
        raise ValueError("last message must be the assistant target")
    category = record.get("category")
    if category in _STRUCTURED:
        target = parse_structured_target(messages[-1]["content"])
        schema = _target_schema(record, target)
        assert schema is not None
        validate_schema(target, schema)
        if category == "plan":
            validate_plan_document(target)
        elif category == "decision":
            validate_decision_document(target)


def validate_published_record(
    record: dict[str, Any],
    *,
    exclusions: ExclusionSet | None = None,
) -> None:
    """Recheck the invariants a training loader relies on."""
    validate_training_record(record)
    if record.get("provenance") not in {"synthetic", "harvested"}:
        raise ValueError("published record has invalid provenance")
    if record.get("split") not in {"train", "validation"}:
        raise ValueError("published record has invalid split")
    if record["provenance"] == "harvested" and (
        not isinstance(record.get("source_ids"), dict) or not record.get("label_tier")
    ):
        raise ValueError("harvested record lacks source or label provenance")
    if record["provenance"] == "harvested" and (
        not isinstance(record.get("schema_name"), str)
        or not isinstance(record.get("corpus_version"), int)
        or not isinstance(record.get("input_sha256"), str)
    ):
        raise ValueError("harvested record lacks schema, corpus version, or input hash")
    active_exclusions = (
        load_exclusions(DEFAULT_EXCLUSIONS_PATH) if exclusions is None else exclusions
    )
    if active_exclusions.contains_any(record):
        raise ValueError("published record contains an excluded id")
    match = _secret_match(record)
    if match is not None:
        raise ValueError(f"published record contains secret:{match}")


def _normalized(record: dict[str, Any]) -> str:
    messages = record["messages"]
    # Long authentic system contracts are intentionally shared by whole
    # categories. Including them would make genuinely different user/target
    # pairs look >97% identical merely because their template is large.
    non_system = [message for message in messages if message["role"] != "system"]
    content = "\n".join(message["content"].casefold() for message in non_system)
    content = re.sub(r"<(?:NAME|PLACE|EMAIL|DATE|PHONE|NUM|URL|ORG|ID)>", "<entity>", content)
    return _SPACE.sub(" ", content).strip()


def _secret_match_system(content: str) -> str | None:
    """Scan a system template while respecting its canonical-JSON line boundaries."""
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("{", "[")):
            try:
                decoded = json.loads(stripped)
            except json.JSONDecodeError:
                pass
            else:
                match = _secret_match(decoded)
                if match is not None:
                    return match
                continue
        match = secrets.check(line)
        if match is not None:
            return match.pattern
    return None


def _secret_match(value: object) -> str | None:
    """Scan the final JSON values without treating JSON escaping as a token.

    Passing the entire encoded document to the entropy detector turns an
    escaped multi-line prompt into one artificial 20+ character token. Walking
    the values is equivalent for real secrets and preserves their true token
    boundaries.
    """
    if isinstance(value, str):
        if value.lstrip().startswith(("{", "[")):
            try:
                decoded = json.loads(value)
            except json.JSONDecodeError:
                pass
            else:
                return _secret_match(decoded)
        match = secrets.check(value)
        return match.pattern if match is not None else None
    if isinstance(value, dict):
        if value.get("role") == "system" and isinstance(value.get("content"), str):
            match = _secret_match_system(value["content"])
            if match is not None:
                return match
            return _secret_match({key: item for key, item in value.items() if key != "content"})
        for key, item in value.items():
            match = _secret_match(key) or _secret_match(item)
            if match is not None:
                return match
    if isinstance(value, list):
        for item in value:
            match = _secret_match(item)
            if match is not None:
                return match
    return None


class CorpusWriter:
    """Apply every corpus gate in its ratified order and publish atomically."""

    def __init__(
        self,
        *,
        exclusions: ExclusionSet | None = None,
        validation_percent: int = 12,
        near_duplicate_threshold: float = 0.97,
    ) -> None:
        if not 10 <= validation_percent <= 15:
            raise ValueError("validation_percent must be between 10 and 15")
        self.exclusions = (
            load_exclusions(DEFAULT_EXCLUSIONS_PATH) if exclusions is None else exclusions
        )
        self.validation_percent = validation_percent
        self.near_duplicate_threshold = near_duplicate_threshold
        self._records: list[dict[str, Any]] = []
        self._normalized: list[str] = []

    @property
    def records(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._records)

    def add(self, record: dict[str, Any], *, provenance: Provenance) -> WriteResult:
        candidate = json.loads(json.dumps(record, ensure_ascii=False))

        # 1. Exclusion is first and examines metadata as well as message bodies.
        if self.exclusions.contains_any(candidate):
            return WriteResult(False, "excluded", None)

        # 2. Validate against the harness's actual category schema.
        try:
            validate_training_record(candidate)
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            return WriteResult(False, f"schema:{error}", None)

        # 3. Re-scan exactly the final example available at this stage.
        match = _secret_match(candidate)
        if match is not None:
            return WriteResult(False, f"secret:{match}", None)

        # 4. Drop exact and near duplicates, independent of record id.
        normalized = _normalized(candidate)
        if any(
            prior == normalized
            or SequenceMatcher(None, prior, normalized, autojunk=False).ratio()
            >= self.near_duplicate_threshold
            for prior in self._normalized
        ):
            return WriteResult(False, "near_duplicate", None)

        # 5. Provenance is writer-owned, never caller-trusted.
        candidate["provenance"] = provenance

        # 6. Split is stable across input ordering and regeneration.
        stable_id = str(candidate.get("id") or normalized)
        bucket = int.from_bytes(hashlib.sha256(stable_id.encode()).digest()[:8], "big") % 100
        candidate["split"] = "validation" if bucket < self.validation_percent else "train"
        self._records.append(candidate)
        self._normalized.append(normalized)
        return WriteResult(True, "", candidate)

    def write(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.tmp")
        body = "".join(
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            for record in self._records
        )
        temporary.write_text(body, encoding="utf-8")
        temporary.replace(target)


def write_corpus(
    path: str | Path,
    records: list[dict[str, Any]],
    *,
    provenance: Provenance,
    exclusions: ExclusionSet | None = None,
) -> list[WriteResult]:
    writer = CorpusWriter(exclusions=exclusions)
    results = [writer.add(record, provenance=provenance) for record in records]
    writer.write(path)
    return results
