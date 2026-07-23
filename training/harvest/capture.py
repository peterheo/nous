"""Real-assembly capture: turn a harvested user turn into an authentic training
input, redacted per §3.

Governed by docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md §3 step 2. The
whole point is fidelity WITHOUT drift: the training input is built by the same
harness assembly the model sees at inference (`build_extraction_messages`), so
this module must never re-hardcode that format.

Order (matches §3): redact the user-derived content FIRST (sensitive-exclude ->
secret-drop -> abstract), then wrap the abstracted content in the pristine,
harness-authored assembly. For extraction the user turn is the only
user-derived part, so redact-then-assemble fully covers the example. Call sites
that embed user data INTO the system/context (control/plan/decision/relevance)
must redact those embedded parts too and are staged separately.
"""

from __future__ import annotations

from dataclasses import dataclass

from harness.llm.client import Message
from harness.memory.extraction import build_extraction_messages
from harness.memory.retrieval import build_relevance_messages
from harness.router.rules import is_transient_smalltalk
from training.harvest.redact import HarvestOutcome, process


@dataclass(frozen=True, slots=True)
class CaptureResult:
    """Outcome of capturing one turn for one call site.

    ``messages`` is the redacted, authentic-assembly INPUT side only. The target
    (the corrected ideal output) is produced by the later labeling stage, never
    by the failing production model.
    """

    kept: bool
    reason: str  # "" when kept; else "smalltalk" | "sensitive:<cat>" | "secret:<pattern>"
    call_site: str
    messages: list[Message] | None
    abstractions: int


def capture_extraction(user_content: str, *, source_kind: str = "session") -> CaptureResult:
    """Capture an extraction training input from one harvested user turn.

    Mirrors the real extractor's smalltalk skip (those turns never reach the
    model, so there is no inference example to match), then applies §3 and wraps
    the abstracted content in the genuine ``build_extraction_messages`` shape.
    """
    if is_transient_smalltalk(user_content):
        return CaptureResult(False, "smalltalk", "extraction", None, 0)
    outcome = process(user_content)
    if not outcome.kept:
        return CaptureResult(False, outcome.reason, "extraction", None, 0)
    messages = build_extraction_messages(outcome.content, source_kind=source_kind)
    return CaptureResult(True, "", "extraction", messages, outcome.abstractions)


# Candidate fields that are user-derived free text and must be redacted. The
# rest (memory_id, trust_tier, provenance) are ids/labels, not user content.
_REDACTED_CANDIDATE_FIELDS = ("subject_key", "value")


def capture_relevance(queries: list[str], candidates: list[dict]) -> CaptureResult:
    """Capture a relevance training input from real queries + candidate memories.

    Redacts the user-derived parts (each query, and each candidate's subject_key
    and value) BEFORE assembling through the harness's own
    ``build_relevance_messages``. Fail-closed: if ANY query or candidate field is
    sensitive-tier or holds a secret, the whole example is dropped — a filtered
    candidate set would change the decision the example teaches.
    """
    abstractions = 0

    def _clean(text: str) -> HarvestOutcome | None:
        nonlocal abstractions
        outcome = process(text)
        if not outcome.kept:
            return None
        abstractions += outcome.abstractions
        return outcome

    clean_queries: list[str] = []
    for query in queries:
        cleaned = _clean(query)
        if cleaned is None:
            return CaptureResult(False, _drop_reason(query), "relevance", None, 0)
        clean_queries.append(cleaned.content)

    clean_candidates: list[dict] = []
    for candidate in candidates:
        new_candidate = dict(candidate)
        for field in _REDACTED_CANDIDATE_FIELDS:
            if field in new_candidate:
                cleaned = _clean(str(new_candidate[field]))
                if cleaned is None:
                    return CaptureResult(
                        False, _drop_reason(str(new_candidate[field])), "relevance", None, 0
                    )
                new_candidate[field] = cleaned.content
        clean_candidates.append(new_candidate)

    payload = {"queries": clean_queries, "candidates": clean_candidates}
    return CaptureResult(True, "", "relevance", build_relevance_messages(payload), abstractions)


def _drop_reason(text: str) -> str:
    """Recompute the drop reason for a rejected field (sensitive vs secret)."""
    return process(text).reason
