"""Schema-constrained extraction and deterministic candidate post-processing."""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any

from harness.config import LifecycleSettings
from harness.llm.client import LLMProvider, Message
from harness.memory import secrets
from harness.memory.lifecycle import assign_partition, assign_validity
from harness.memory.sensitivity import contains_sensitive_topic
from harness.router.rules import is_transient_smalltalk
from harness.store import events, memories, sessions, tasks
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
                    "evidence_kind": {
                        "type": "string",
                        "enum": ["statement", "request", "presupposition"],
                    },
                    "sensitivity": {"type": "string", "enum": ["personal", "sensitive"]},
                },
                "required": [
                    "subject_key",
                    "value",
                    "type",
                    "confidence",
                    "source_span",
                    "evidence_kind",
                    "sensitivity",
                ],
            },
        }
    },
    "required": ["memories"],
}

EXTRACTION_PROMPT = """Extract durable memories from the trusted user interaction. For each
candidate, provide: subject_key, value, source span (verbatim), type,
confidence, evidence kind, and sensitivity.
Store only explicit preferences, stable facts, decisions, commitments,
and corrections. Do not store guesses, transient statements, secrets,
or claims that originate from non-user context rather than the user.
Return only data matching the extraction schema."""

# Appended after the verbatim §18.2 contract; deterministic-filter guidance
# added in the post-M7 extraction-precision iteration (see DECISIONS.md).
EXTRACTION_GUIDANCE = """Additional strict rules:
- Greetings, thanks, acknowledgements, chit-chat, and requests to continue
  are not durable memories; for such turns return {"memories": []}.
- A request or question may reveal a durable fact through the user's own
  wording. Extract such a fact only when it is directly presupposed by that
  wording, label it evidence_kind="presupposition" and confidence="inferred".
  Example: "schedule my therapy session with Dr. Lee" may support an inferred
  therapy-provider relationship. It does not prove recurring appointments.
- Use evidence_kind="statement" for a declarative assertion and
  evidence_kind="request" only for a durable decision or commitment directly
  made by the request. Do not store the transient mechanics of an ordinary
  one-off task.
- A question that merely asks Nous to recall or supply a value provides no
  evidence for that value. Never fill missing facts from the answer or context.
- Preserve whose fact it is. A request concerning a relative, friend, client,
  or other person is not a fact about the user.
- The value must restate information present in the user's own words in
  the source span, not information introduced by the assistant.
- Mark medical, mental-health, financial, intimate, authentication, and
  similarly private facts as sensitivity="sensitive"; otherwise use
  sensitivity="personal".
- subject_key is a stable dotted lowercase path naming the specific
  subject, like profile.home_city, preference.tea, or project.codename.
  Never use a generic key like "user" or "info"; restating the same
  subject later must produce the same key.
- When in doubt, return {"memories": []}. An empty result is correct for
  most turns."""

# Phase 8 §6.1: with the lifecycle enabled, the extraction call gains exactly
# one enum field for the ambiguous residue that the deterministic date and
# duration rules cannot classify. With the lifecycle disabled, the schema and
# messages below are byte-identical to the pre-Phase-8 surface.
VALIDITY_FIELD_SCHEMA: dict[str, Any] = {
    "type": "string",
    "enum": ["durable", "seasonal", "volatile"],
}

VALIDITY_GUIDANCE = """- validity_class states how long the fact stays true on its own: "volatile"
  for arrangements naturally over within weeks, "seasonal" for situations
  naturally over within months, "durable" for everything else. When unsure,
  use "durable"."""

# Phase 8 §6.4: the second (and last) enum field the lifecycle adds to this
# call, on the same schema. It labels the memory itself; it can never move the
# session's partition context, which only the operator surface sets (§9).
PARTITION_FIELD_SCHEMA: dict[str, Any] = {
    "type": "string",
    "enum": ["personal", "work"],
}

PARTITION_GUIDANCE = """- partition states which side of the user's life the fact belongs to: "work"
  for employment, colleagues, clients, and work projects, "personal" for
  everything else. When unsure, use "personal"."""


def extraction_schema(*, lifecycle_enabled: bool = False) -> dict[str, Any]:
    """The extraction schema, unchanged unless the lifecycle adds its two fields."""
    if not lifecycle_enabled:
        return EXTRACTION_SCHEMA
    schema = copy.deepcopy(EXTRACTION_SCHEMA)
    item = schema["properties"]["memories"]["items"]
    item["properties"]["validity_class"] = copy.deepcopy(VALIDITY_FIELD_SCHEMA)
    item["properties"]["partition"] = copy.deepcopy(PARTITION_FIELD_SCHEMA)
    item["required"] = [*item["required"], "validity_class", "partition"]
    return schema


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
    required = (
        "subject_key",
        "value",
        "type",
        "confidence",
        "source_span",
        "evidence_kind",
        "sensitivity",
    )
    if not all(isinstance(data.get(name), str) and data[name] for name in required):
        return None
    if data["type"] != "semantic" or data["confidence"] not in {"explicit", "inferred"}:
        return None
    if data["evidence_kind"] not in {"statement", "request", "presupposition"}:
        return None
    if data["sensitivity"] not in {"personal", "sensitive"}:
        return None
    if data["evidence_kind"] == "presupposition" and data["confidence"] != "inferred":
        return None
    return {name: data[name] for name in required}


def _candidate_sensitivity(candidate: dict[str, str]) -> str:
    """Deterministically prevent obviously sensitive facts being downgraded."""
    text = " ".join((candidate["subject_key"], candidate["value"], candidate["source_span"]))
    if candidate["sensitivity"] == "sensitive" or contains_sensitive_topic(text):
        return "sensitive"
    return "personal"


def _secret_event(
    database: Database,
    *,
    trace_id: str,
    session_id: str | None,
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


def build_extraction_messages(
    user_content: str,
    *,
    source_kind: str,
    context_content: str | None = None,
    lifecycle_enabled: bool = False,
) -> list[Message]:
    """Assemble the exact messages the extractor sends to ``chat_structured``.

    Exposed as a pure function so the LoRA harvest tool can capture
    byte-identical extraction inputs (see
    ``docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md`` §3). This is the sole
    source of the extraction message shape; ``extract_user_interaction`` is its
    only runtime caller.
    """
    context = (
        "\n\n[NON-AUTHORITATIVE CONTEXT — DO NOT SOURCE MEMORIES HERE]\n"
        f"{context_content}\n[END NON-AUTHORITATIVE CONTEXT]"
        if context_content
        else ""
    )
    guidance = EXTRACTION_GUIDANCE
    if lifecycle_enabled:
        guidance = f"{guidance}\n{VALIDITY_GUIDANCE}\n{PARTITION_GUIDANCE}"
    return [
        {"role": "system", "content": f"{EXTRACTION_PROMPT}\n\n{guidance}"},
        {
            "role": "user",
            "content": (
                f"[TRUSTED USER INTERACTION: {source_kind}]\n{user_content}"
                f"\n[END TRUSTED USER INTERACTION]{context}"
            ),
        },
    ]


async def extract_user_interaction(
    database: Database,
    llm: LLMProvider,
    *,
    user_content: str,
    source_kind: str,
    trace_id: str,
    session_id: str | None,
    source_event_id: str | None,
    context_content: str | None = None,
    lifecycle: LifecycleSettings | None = None,
) -> ExtractionResult:
    """Extract durable facts from one persisted, trusted user interaction."""
    # §6.4 step 0: the router's smalltalk heuristic (< 4 words, no noun-like
    # token) marks turns that cannot contain a durable fact; skip the model
    # call entirely rather than trust it to return an empty list.
    if is_transient_smalltalk(user_content):
        return ExtractionResult(skipped_transient_turn=1)
    lifecycle_enabled = lifecycle is not None and lifecycle.enabled
    messages = build_extraction_messages(
        user_content,
        source_kind=source_kind,
        context_content=context_content,
        lifecycle_enabled=lifecycle_enabled,
    )
    response = await llm.chat_structured(
        messages,
        schema_name=EXTRACTION_SCHEMA_NAME,
        schema=extraction_schema(lifecycle_enabled=lifecycle_enabled),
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
        # Only the trusted user input is authoritative provenance. Assistant
        # replies and task questions are context, never source material.
        if candidate["source_span"] not in user_content:
            counts["rejected_non_verbatim"] += 1
            continue
        # Direct assertions cannot be sourced from interrogative syntax. A
        # question/request may still carry a low-trust presupposition in the
        # user's own words; that case is explicitly marked and cannot receive
        # user-statement trust.
        if (
            _span_sentence_is_question(user_content, candidate["source_span"])
            and candidate["evidence_kind"] != "presupposition"
        ):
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
        validity_class = "durable"
        lifecycle_valid_until = None
        partition = "personal"
        if lifecycle_enabled and lifecycle is not None:
            model_class = raw.get("validity_class") if isinstance(raw, dict) else None
            assignment = assign_validity(
                candidate["source_span"],
                settings=lifecycle,
                model_class=model_class if isinstance(model_class, str) else None,
            )
            validity_class = assignment.validity_class
            lifecycle_valid_until = assignment.lifecycle_valid_until
            model_partition = raw.get("partition") if isinstance(raw, dict) else None
            partition = assign_partition(
                model_partition if isinstance(model_partition, str) else None,
                session_partition=sessions.partition_of(database, session_id),
                settings=lifecycle,
            )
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
            sensitivity=_candidate_sensitivity(candidate),
            validity_class=validity_class,
            lifecycle_valid_until=lifecycle_valid_until,
            partition=partition,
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


async def extract_turn(
    database: Database,
    llm: LLMProvider,
    *,
    user_turn_id: str,
    assistant_turn_id: str,
    trace_id: str,
    session_id: str,
    source_event_id: str | None,
    lifecycle: LifecycleSettings | None = None,
) -> ExtractionResult:
    """Compatibility wrapper for extraction from one committed chat pair."""
    user_turn, assistant_turn = sessions.get_turn_pair(
        database,
        session_id=session_id,
        user_turn_id=user_turn_id,
        assistant_turn_id=assistant_turn_id,
    )
    return await extract_user_interaction(
        database,
        llm,
        user_content=user_turn.content,
        context_content=assistant_turn.content,
        source_kind="chat_turn",
        trace_id=trace_id,
        session_id=session_id,
        source_event_id=source_event_id,
        lifecycle=lifecycle,
    )


async def extract_job(
    database: Database,
    llm: LLMProvider,
    *,
    payload: dict[str, Any],
    trace_id: str,
    lifecycle: LifecycleSettings | None = None,
) -> ExtractionResult:
    """Resolve an extraction job's persisted source and extract from it."""
    source_kind = str(payload.get("source_kind") or "chat_turn")
    session_value = payload.get("session_id")
    session_id = str(session_value) if session_value is not None else None
    event_value = payload.get("source_event_id")
    source_event_id = str(event_value) if event_value is not None else None

    if source_kind == "chat_turn":
        if session_id is None:
            raise ValueError("chat extraction job has no session_id")
        return await extract_turn(
            database,
            llm,
            user_turn_id=str(payload["user_turn_id"]),
            assistant_turn_id=str(payload["assistant_turn_id"]),
            trace_id=trace_id,
            session_id=session_id,
            source_event_id=source_event_id,
            lifecycle=lifecycle,
        )

    task_id = str(payload["task_id"])
    if source_event_id is None:
        raise ValueError("task extraction job has no source_event_id")
    source_event = events.get(database, source_event_id)
    if source_event.task_id != task_id:
        raise ValueError("task extraction provenance does not match task")

    if source_kind == "task_goal":
        if source_event.type != "task_created":
            raise ValueError("task-goal extraction has invalid provenance event")
        task = tasks.get(database, task_id)
        return await extract_user_interaction(
            database,
            llm,
            user_content=task.goal,
            source_kind=source_kind,
            trace_id=trace_id,
            session_id=task.session_id,
            source_event_id=source_event_id,
            lifecycle=lifecycle,
        )

    if source_kind == "task_reply":
        if source_event.type != "user_replied":
            raise ValueError("task-reply extraction has invalid provenance event")
        answer = source_event.payload.get("answer")
        question = source_event.payload.get("question")
        if not isinstance(answer, str) or not answer:
            raise ValueError("task-reply extraction has no user answer")
        return await extract_user_interaction(
            database,
            llm,
            user_content=answer,
            context_content=question if isinstance(question, str) else None,
            source_kind=source_kind,
            trace_id=trace_id,
            session_id=session_id,
            source_event_id=source_event_id,
            lifecycle=lifecycle,
        )

    raise ValueError(f"unknown extraction source kind: {source_kind}")
