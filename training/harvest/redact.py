"""§3 redaction-and-abstraction pipeline for live-session harvesting.

Governed by docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md §3 (ratified
2026-07-23). This module enforces the gates that keep verbatim user content and
sensitive-tier turns out of the training set. It imports harness read-only and
never imports the training/GPU stack.

Two HARD GATES (must never be relaxed — they are the reason the amendment was
ratifiable):
  1. sensitive-tier turns are dropped WHOLE (never abstracted, never kept).
  2. any example with a detected secret is dropped WHOLE.

One BEST-EFFORT FLOOR (documented as insufficient on its own):
  3. entity abstraction replaces identifying tokens with typed placeholders.
     The deterministic implementation here is a conservative FLOOR that
     over-abstracts and over-drops on purpose. It is NOT a guarantee of
     de-identification of arbitrary free text; a model-based NER pass is the
     intended enhancement before any real harvest is trusted. Ratification
     accepted the abstracted-residual risk (§2) only alongside detachability
     and rebuild-and-exclude — not on the strength of this floor alone.

The pipeline covers §3 steps 2-4 (sensitive-exclude -> secret-drop ->
abstract). Consent scope (step 1) and target correction / schema+dedup gates
(steps 5-6) are the caller's responsibility.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from harness.memory import secrets
from harness.memory.sensitivity import contains_sensitive_topic

# --- Gate 1: sensitive-tier detection (conservative; over-dropping is safe) ---
# Mirrors the sensitivity="sensitive" classes named in the extraction guidance:
# medical, mental-health, financial, intimate, authentication. Keyword floors
# will drop benign turns that merely mention these words; that is the accepted
# failure direction.
_SENSITIVE_PATTERNS: dict[str, re.Pattern[str]] = {
    "health": re.compile(
        r"\b(?:allerg\w*|diagnos\w*|prescri\w*|insulin|dosage|dose|symptom\w*|disease|cancer|"
        r"diabet\w*|medication|blood pressure|surgery|clinic|hospital|doctor|physician|illness|"
        r"chronic)\b",
        re.I,
    ),
    "mental_health": re.compile(
        r"\b(?:anxiety|depress\w*|therapist|therapy|counsel\w*|psychiatr\w*|psycholog\w*|"
        r"mental health|panic attack|trauma|ptsd|bipolar)\b",
        re.I,
    ),
    "financial": re.compile(
        r"\b(?:mortgage|salary|income|account number|routing number|credit card|debit|debt|loan|"
        r"balance|tax return|investment|bank(?:ing)?)\b",
        re.I,
    ),
    "intimate": re.compile(
        r"\b(?:divorce|affair|dating|sexual|pregnan\w*|miscarriage)\b",
        re.I,
    ),
    "authentication": re.compile(
        r"\b(?:password|passcode|api key|secret key|credential\w*|ssn|social security|otp|2fa|"
        r"\bpin\b)\b",
        re.I,
    ),
}

# --- Gate 3: entity abstraction (typed placeholders). Order matters: structured
# tokens first, then proper-noun runs, then cue-based single names. ---
_ABSTRACTORS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "<EMAIL>"),
    (re.compile(r"https?://\S+"), "<URL>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), "<DATE>"),
    (
        re.compile(
            r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}"
            r"(?:,\s*\d{4})?\b"
        ),
        "<DATE>",
    ),
    (re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b"), "<DATE>"),
    (re.compile(r"\b\+?\d{1,3}[-.\s]?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b"), "<PHONE>"),
    (re.compile(r"\b\d{4,}\b"), "<NUM>"),
    # Titled names: Dr./Mr./Mrs./Ms./Prof. Surname
    (re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Miss|Prof)\.?\s+[A-Z][a-z]+"), "<NAME>"),
    # Runs of two or more capitalised words (person/place/org names).
    (re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b"), "<NAME>"),
]
# Cue-based single capitalised token (keeps the cue word, abstracts the name).
_CUE_NAME = re.compile(r"\b(my|named|called)\s+([A-Z][a-z]+)")
_CUE_PLACE = re.compile(r"\b(in|at|from|to)\s+([A-Z][a-z]+)")


@dataclass(frozen=True, slots=True)
class HarvestOutcome:
    """Result of running one turn/example through the §3 pipeline."""

    kept: bool
    reason: str  # "" when kept; otherwise "sensitive:<cat>" or "secret:<pattern>"
    content: str  # abstracted content when kept; "" when dropped
    abstractions: int  # number of placeholder substitutions applied


def sensitive_tier(text: str) -> str | None:
    """Return the matched sensitive category, or None. Errs toward matching.

    Union of two detectors, so the harvester can never KEEP a turn the harness
    itself treats as sensitive: the local category floor first (for a specific
    reason label), then the harness's own ``contains_sensitive_topic`` as the
    authoritative catch-all (reason ``"harness"`` — e.g. a bare ``Dr.`` title the
    floor misses). Over-dropping is the safe direction.
    """
    for category, pattern in _SENSITIVE_PATTERNS.items():
        if pattern.search(text):
            return category
    if contains_sensitive_topic(text):
        return "harness"
    return None


def abstract_entities(text: str) -> tuple[str, int]:
    """Replace identifying tokens with typed placeholders. Best-effort floor."""
    count = 0

    def _sub(pattern: re.Pattern[str], repl: str, s: str) -> str:
        nonlocal count
        s, n = pattern.subn(repl, s)
        count += n
        return s

    for pattern, repl in _ABSTRACTORS:
        text = _sub(pattern, repl, text)
    text = _sub(_CUE_NAME, r"\1 <NAME>", text)
    text = _sub(_CUE_PLACE, r"\1 <PLACE>", text)
    return text, count


def process(content: str) -> HarvestOutcome:
    """Run §3 steps 2-4 on one example's content. Fail-closed: drop on any gate."""
    category = sensitive_tier(content)
    if category is not None:
        return HarvestOutcome(
            kept=False, reason=f"sensitive:{category}", content="", abstractions=0
        )
    match = secrets.check(content)
    if match is not None:
        return HarvestOutcome(
            kept=False, reason=f"secret:{match.pattern}", content="", abstractions=0
        )
    abstracted, n = abstract_entities(content)
    return HarvestOutcome(kept=True, reason="", content=abstracted, abstractions=n)
