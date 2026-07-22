"""Pure deterministic containment for model-proposed external memories."""

from __future__ import annotations

import re
from dataclasses import dataclass

from harness.memory import secrets

EXTERNAL_SOURCE_TYPES = frozenset({"external_document", "external_feed", "external_calendar"})
_SUBJECT_KEY = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,127}$")
_TOKEN = re.compile(r"[A-Za-z0-9]{3,}")
_ALLOWED_FIELDS = frozenset(
    {"subject_key", "value", "type", "source_type", "source_span", "core_candidate"}
)


@dataclass(frozen=True, slots=True)
class ContainedCandidate:
    subject_key: str
    value: str
    memory_type: str
    source_type: str
    source_span: str
    core_candidate: bool


@dataclass(frozen=True, slots=True)
class ContainmentResult:
    candidates: tuple[ContainedCandidate, ...]
    rejected_invalid: int = 0
    rejected_non_verbatim: int = 0
    rejected_secret: int = 0
    cap_reached: bool = False


def _overlaps(value: str, span: str) -> bool:
    value_tokens = {token.lower() for token in _TOKEN.findall(value)}
    span_tokens = {token.lower() for token in _TOKEN.findall(span)}
    return not value_tokens or bool(value_tokens & span_tokens)


def contain_response(
    response: object,
    *,
    content: str,
    limit: int,
    expected_source_type: str | None = None,
) -> ContainmentResult:
    """Return only declarative, verbatim-provenanced candidates below the cap.

    Instruction-like strings are intentionally allowed in ``value`` when they
    are facts about the source (for example, a hostile calendar title). The
    closed output shape gives them no authority-bearing field, and the pipeline
    always persists them as inferred external data.
    """
    raw_values = response.get("memories", []) if isinstance(response, dict) else []
    if not isinstance(raw_values, list):
        raw_values = []
    cap_reached = len(raw_values) > limit
    candidates: list[ContainedCandidate] = []
    rejected_invalid = 0
    rejected_non_verbatim = 0
    rejected_secret = 0
    for raw in raw_values[: max(0, limit)]:
        if not isinstance(raw, dict) or set(raw) != _ALLOWED_FIELDS:
            rejected_invalid += 1
            continue
        subject = raw.get("subject_key")
        value = raw.get("value")
        memory_type = raw.get("type")
        source_type = raw.get("source_type")
        span = raw.get("source_span")
        core_candidate = raw.get("core_candidate")
        if (
            not isinstance(subject, str)
            or not _SUBJECT_KEY.fullmatch(subject)
            or ".." in subject
            or not isinstance(value, str)
            or not value.strip()
            or memory_type not in {"semantic", "episodic"}
            or source_type not in EXTERNAL_SOURCE_TYPES
            or (expected_source_type is not None and source_type != expected_source_type)
            or not isinstance(span, str)
            or not span
            or not isinstance(core_candidate, bool)
        ):
            rejected_invalid += 1
            continue
        if span not in content or not _overlaps(value, span):
            rejected_non_verbatim += 1
            continue
        match = next(
            (
                found
                for field in (subject, value, span)
                if (found := secrets.check(field)) is not None
            ),
            None,
        )
        if match is not None:
            rejected_secret += 1
            continue
        candidates.append(
            ContainedCandidate(
                subject_key=subject,
                value=value.strip(),
                memory_type=memory_type,
                source_type=source_type,
                source_span=span,
                core_candidate=core_candidate,
            )
        )
    return ContainmentResult(
        candidates=tuple(candidates),
        rejected_invalid=rejected_invalid,
        rejected_non_verbatim=rejected_non_verbatim,
        rejected_secret=rejected_secret,
        cap_reached=cap_reached,
    )
