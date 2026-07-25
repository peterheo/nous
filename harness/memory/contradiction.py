"""Contradiction detection and digest assembly (BUILD_SPEC_PHASE8 §6.3, M32).

Detection is deterministic-first: candidate pairs are the parallel
same-subject rows the supersession machinery already leaves behind; the
resident model gets exactly one deterministically-generated pair per call
and answers a binary schema-constrained question (§0.3 call 3). A failed
call is conservative: nothing is recorded and the pair is re-detected on a
later pass. Digest assembly itself is arithmetic — zero model calls.
"""

from __future__ import annotations

import json

from harness.config import LifecycleSettings
from harness.llm.client import LLMProvider, Message, StructuredOutputError
from harness.memory.retrieval import trust_tier
from harness.store import contradictions
from harness.store.db import Database

CONTRADICTION_SCHEMA_NAME = "contradiction_confirmation"
CONTRADICTION_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"contradiction": {"type": "boolean"}},
    "required": ["contradiction"],
    "additionalProperties": False,
}

CONTRADICTION_PROMPT = (
    "Two stored memories about the same subject are shown. Answer whether they "
    "make mutually incompatible claims — both cannot be true at once. Differing "
    "detail, phrasing, or scope is not a contradiction. Return only the required "
    "JSON object."
)


def build_confirmation_messages(payload: dict) -> list[Message]:
    """Assemble the exact messages the confirmation call sends to ``chat_structured``."""
    return [
        {"role": "system", "content": CONTRADICTION_PROMPT},
        {"role": "user", "content": json.dumps(payload, separators=(",", ":"))},
    ]


async def detect_and_digest(
    database: Database,
    llm: LLMProvider,
    *,
    settings: LifecycleSettings,
    trace_id: str,
) -> int:
    """Confirm deterministic candidate pairs and batch them into the open digest."""
    if not settings.enabled:
        return 0
    recorded = 0
    for a, b in contradictions.pair_candidates(database, limit=settings.digest_max_items):
        payload = {
            "memory_a": {
                "subject_key": a.subject_key,
                "value": a.value,
                "trust_tier": trust_tier(a),
            },
            "memory_b": {
                "subject_key": b.subject_key,
                "value": b.value,
                "trust_tier": trust_tier(b),
            },
        }
        try:
            result = await llm.chat_structured(
                build_confirmation_messages(payload),
                schema_name=CONTRADICTION_SCHEMA_NAME,
                schema=CONTRADICTION_SCHEMA,
            )
        except StructuredOutputError:
            continue
        if result.get("contradiction") is not True:
            continue
        digest_id = contradictions.record_pair(
            database,
            memory_id_a=a.memory_id,
            memory_id_b=b.memory_id,
            max_items=settings.digest_max_items,
            trace_id=trace_id,
        )
        if digest_id is None:
            break  # open digest is full; remaining pairs wait for the next pass
        recorded += 1
    return recorded
