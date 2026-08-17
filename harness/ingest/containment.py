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
# Phase 8 §6.1's one added enum field, on the external path as of 2026-08-17.
# The shape stays exact in both directions: absent while the lifecycle is off,
# required while it is on, so neither state silently tolerates the other's
# candidate.
_VALIDITY_FIELD = "validity_class"
_LIFECYCLE_FIELDS = frozenset({_VALIDITY_FIELD})
_VALIDITY_CLASSES = frozenset({"durable", "seasonal", "volatile"})


@dataclass(frozen=True, slots=True)
class ContainedCandidate:
    subject_key: str
    value: str
    memory_type: str
    source_type: str
    source_span: str
    core_candidate: bool
    # The model's proposed class, already narrowed to the enum. It is not the
    # final one: `assign_validity` runs the deterministic date rules over the
    # span first and overrules this when the document states an end date. The
    # horizon is filled in there, which is why it lands `None` here.
    validity_class: str = "durable"
    lifecycle_valid_until: str | None = None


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
    lifecycle_enabled: bool = False,
) -> ContainmentResult:
    """Return only declarative, verbatim-provenanced candidates below the cap.

    Instruction-like strings are intentionally allowed in ``value`` when they
    are facts about the source (for example, a hostile calendar title). The
    closed output shape gives them no authority-bearing field, and the pipeline
    always persists them as inferred external data.
    """
    allowed_fields = _ALLOWED_FIELDS | _LIFECYCLE_FIELDS if lifecycle_enabled else _ALLOWED_FIELDS
    raw_values = response.get("memories", []) if isinstance(response, dict) else []
    if not isinstance(raw_values, list):
        raw_values = []
    cap_reached = len(raw_values) > limit
    candidates: list[ContainedCandidate] = []
    rejected_invalid = 0
    rejected_non_verbatim = 0
    rejected_secret = 0
    for raw in raw_values[: max(0, limit)]:
        if not isinstance(raw, dict) or set(raw) != allowed_fields:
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
        # An unknown class resolves to `durable` rather than rejecting the
        # candidate, on `assign_validity`'s own reasoning: a wrongly-durable
        # memory costs a later review, and dropping the candidate loses the
        # fact outright. The grammar already constrains this field; we do not
        # own the grammar, so the value is narrowed here too.
        proposed = raw.get(_VALIDITY_FIELD) if lifecycle_enabled else None
        candidates.append(
            ContainedCandidate(
                subject_key=subject,
                value=value.strip(),
                memory_type=memory_type,
                source_type=source_type,
                source_span=span,
                core_candidate=core_candidate,
                validity_class=proposed if proposed in _VALIDITY_CLASSES else "durable",
            )
        )
    return ContainmentResult(
        candidates=tuple(candidates),
        rejected_invalid=rejected_invalid,
        rejected_non_verbatim=rejected_non_verbatim,
        rejected_secret=rejected_secret,
        cap_reached=cap_reached,
    )
