"""Schema-constrained extraction and deterministic candidate post-processing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from harness.llm.client import LLMProvider, Message
from harness.memory import secrets
from harness.router.rules import is_transient_smalltalk
from harness.store import events, memories, sessions
from harness.store.db import Database, transaction

EXTRACTION_SCHEMA_NAME = "memory_extraction"
# Extraction emits a LIST of memories; the 300-token control default
# truncates fact-dense turns mid-JSON (observed live: dead extract job on a
# multi-fact turn). Sized for ~15 candidates. See DECISIONS.md 2026-07-12.
EXTRACTION_MAX_OUTPUT_TOKENS = 900
EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "memories": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "subject_key": {"type": "string"},
                    "value": {"type": "string"},
                    "type": {"type": "string", "enum": ["semantic"]},
                    "confidence": {"type": "string", "enum": ["explicit", "inferred"]},
                    "source_span": {"type": "string"},
                },
                "required": ["subject_key", "value", "type", "confidence", "source_span"],
            },
        }
    },
    "required": ["memories"],
}

EXTRACTION_PROMPT = """Extract durable memories from the committed turn. For each candidate,
provide: subject_key, value, source span (verbatim), and type.
Store only explicit preferences, stable facts, decisions, commitments,
and corrections. Do not store guesses, transient statements, secrets,
or claims that originate from the assistant rather than the user.
Return only data matching the extraction schema."""

# Appended after the verbatim §18.2 contract; deterministic-filter guidance
# added in the post-M7 extraction-precision iteration (see DECISIONS.md).
EXTRACTION_GUIDANCE = """Additional strict rules:
- Greetings, thanks, acknowledgements, chit-chat, and requests to continue
  are not durable memories; for such turns return {"memories": []}.
- Never derive a memory from a question the user asks. Questions are not
  statements of fact, even when the assistant answers them.
- The value must restate information present in the user's own words in
  the source span, not information introduced by the assistant.
- subject_key is a stable dotted lowercase path naming the specific
  subject, like profile.home_city, preference.tea, or project.codename.
  Never use a generic key like "user" or "info"; restating the same
  subject later must produce the same key.
- When in doubt, return {"memories": []}. An empty result is correct for
  most turns."""

_OVERLAP_TOKEN = re.compile(r"[A-Za-z0-9]{3,}")
_OVERLAP_STOPWORDS = {
    "all",
    "and",
    "any",
    "are",
    "but",
    "for",
    "from",
    "has",
    "have",
    "not",
    "that",
    "the",
    "this",
    "was",
    "were",
    "with",
    "you",
    "your",
}
_INTERROGATIVE_LEADS = {
    "what",
    "which",
    "when",
    "where",
    "who",
    "whom",
    "whose",
    "why",
    "how",
    "do",
    "does",
    "did",
    "is",
    "are",
    "am",
    "can",
    "could",
    "would",
    "will",
    "should",
    "shall",
}
_SENTENCE_TERMINATORS = ".!?\n"


def _span_sentence_is_question(content: str, span: str) -> bool:
    """True when the user sentence containing the span is interrogative."""
    if "?" in span:
        return True
    start = content.find(span)
    if start < 0:
        return False
    # Search from the beginning of the span so a terminator included in the
    # verbatim provenance closes that sentence. Starting after the span made
    # a following question mark classify the preceding statement as a
    # question ("I live in Falls Church. Where should we go?").
    for character in content[start:]:
        if character in _SENTENCE_TERMINATORS:
            if character == "?":
                return True
            break
    sentence_start = max(content.rfind(t, 0, start) for t in _SENTENCE_TERMINATORS) + 1
    words = _OVERLAP_TOKEN.findall(content[sentence_start : start + len(span)])
    return bool(words) and words[0].lower() in _INTERROGATIVE_LEADS


def _value_overlaps_span(value: str, span: str) -> bool:
    """True when the value restates at least one contentful span token."""
    value_tokens = {
        token.lower()
        for token in _OVERLAP_TOKEN.findall(value)
        if token.lower() not in _OVERLAP_STOPWORDS
    }
    if not value_tokens:
        return True  # nothing contentful to anchor; other checks still apply
    span_tokens = {token.lower() for token in _OVERLAP_TOKEN.findall(span)}
    return bool(value_tokens & span_tokens)


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    written: int = 0
    superseded: int = 0
    conflicts: int = 0
    rejected_non_verbatim: int = 0
    rejected_secret: int = 0
    rejected_tombstone: int = 0
    rejected_invalid: int = 0
    rejected_interrogative: int = 0
    rejected_no_overlap: int = 0
    skipped_transient_turn: int = 0


def _candidate(data: object) -> dict[str, str] | None:
    if not isinstance(data, dict):
        return None
    required = ("subject_key", "value", "type", "confidence", "source_span")
    if not all(isinstance(data.get(name), str) and data[name] for name in required):
        return None
    if data["type"] != "semantic" or data["confidence"] not in {"explicit", "inferred"}:
        return None
    return {name: data[name] for name in required}


def _secret_event(
    database: Database,
    *,
    trace_id: str,
    session_id: str,
    pattern: str,
) -> None:
    with transaction(database) as connection:
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="secret_rejected",
            payload={"pattern": pattern},
        )


async def extract_turn(
    database: Database,
    llm: LLMProvider,
    *,
    user_turn_id: str,
    assistant_turn_id: str,
    trace_id: str,
    session_id: str,
    source_event_id: str | None,
) -> ExtractionResult:
    """Extract durable user-sourced facts from one committed turn pair."""
    user_turn, assistant_turn = sessions.get_turn_pair(
        database,
        session_id=session_id,
        user_turn_id=user_turn_id,
        assistant_turn_id=assistant_turn_id,
    )
    # §6.4 step 0: the router's smalltalk heuristic (< 4 words, no noun-like
    # token) marks turns that cannot contain a durable fact; skip the model
    # call entirely rather than trust it to return an empty list.
    if is_transient_smalltalk(user_turn.content):
        return ExtractionResult(skipped_transient_turn=1)
    messages: list[Message] = [
        {"role": "system", "content": f"{EXTRACTION_PROMPT}\n\n{EXTRACTION_GUIDANCE}"},
        {
            "role": "user",
            "content": (
                f"[USER TURN]\n{user_turn.content}\n\n[ASSISTANT TURN]\n{assistant_turn.content}"
            ),
        },
    ]
    response = await llm.chat_structured(
        messages,
        schema_name=EXTRACTION_SCHEMA_NAME,
        schema=EXTRACTION_SCHEMA,
        max_output_tokens=EXTRACTION_MAX_OUTPUT_TOKENS,
    )
    raw_candidates = response.get("memories", [])
    if not isinstance(raw_candidates, list):
        raw_candidates = []

    counts = {
        "written": 0,
        "superseded": 0,
        "conflicts": 0,
        "rejected_non_verbatim": 0,
        "rejected_secret": 0,
        "rejected_tombstone": 0,
        "rejected_invalid": 0,
        "rejected_interrogative": 0,
        "rejected_no_overlap": 0,
    }
    for raw in raw_candidates:
        candidate = _candidate(raw)
        if candidate is None:
            counts["rejected_invalid"] += 1
            continue
        # Extracted semantic records are user_statement sourced, so only the
        # user half of the pair is authoritative provenance.
        if candidate["source_span"] not in user_turn.content:
            counts["rejected_non_verbatim"] += 1
            continue
        # §6.4 step 1a: a question is not a statement of fact — reject spans
        # whose containing user sentence is interrogative.
        if _span_sentence_is_question(user_turn.content, candidate["source_span"]):
            counts["rejected_interrogative"] += 1
            continue
        # §6.4 step 1b: the value must restate the span, not the assistant's
        # reply — reject values sharing no contentful token with their span.
        if not _value_overlaps_span(candidate["value"], candidate["source_span"]):
            counts["rejected_no_overlap"] += 1
            continue
        match = None
        for field in ("value", "source_span", "subject_key"):
            match = secrets.check(candidate[field])
            if match is not None:
                break
        if match is not None:
            _secret_event(
                database,
                trace_id=trace_id,
                session_id=session_id,
                pattern=match.pattern,
            )
            counts["rejected_secret"] += 1
            continue
        result = memories.write_candidate(
            database,
            subject_key=candidate["subject_key"],
            value=candidate["value"],
            memory_type=candidate["type"],
            source_type=(
                "user_statement" if candidate["confidence"] == "explicit" else "system_inference"
            ),
            confidence=candidate["confidence"],
            source_span=candidate["source_span"],
            source_event_id=source_event_id,
            trace_id=trace_id,
            session_id=session_id,
        )
        if result.status == "written":
            counts["written"] += 1
        elif result.status == "superseded":
            counts["superseded"] += 1
        elif result.status == "conflict":
            counts["conflicts"] += 1
        elif result.status == "tombstoned":
            counts["rejected_tombstone"] += 1
    return ExtractionResult(**counts)
