"""Hybrid FTS/vector retrieval with reciprocal-rank fusion and hard policy filters."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from harness.config import LifecycleSettings, MemorySettings, estimate_tokens
from harness.llm.client import LLMProvider, Message
from harness.memory.lifecycle import age_days, staleness_factor
from harness.store import artifacts as artifact_store
from harness.store import ingest as ingest_store
from harness.store import memories
from harness.store.db import Database

_SOURCE_TRUST = {
    "assistant_claim": 1,
    "system_inference": 2,
    "external_document": 3,
    "external_feed": 3,
    "external_calendar": 3,
    "tool_observation": 4,
    "user_statement": 5,
}
# §6.3 amendment 2026-08-18: the trust hierarchy multiplies the fused score
# instead of only breaking ties inside it. RRF scores are 1/(rrf_k + rank), so
# with rrf_k=60 the whole k=20 ranking spans a ratio of 61/80 ≈ 0.76 — the
# tie-break below could never fire on real data, and 249 ingested document
# rows outranked the operator's own statements by lexical accident. At 0.55,
# an external row must appear in BOTH arms to outrank a single-arm human fact,
# which is the intended reading of Phase 7 §6's "observed, not confirmed".
# Ordering WITHIN a tier is untouched, so a corpus of one source type ranks
# exactly as it did before. Evidence: DECISIONS.md 2026-08-18.
_SOURCE_WEIGHT = {
    "assistant_claim": 0.35,
    "system_inference": 0.45,
    "external_document": 0.55,
    "external_feed": 0.55,
    "external_calendar": 0.55,
    "tool_observation": 0.85,
    "user_statement": 1.0,
}
_ALLOWED_SENSITIVITY = {"public", "personal"}
_QUERY_TOKEN = re.compile(r"\w+", re.UNICODE)
_MAX_PARALLEL_RETRIEVAL_READS = 4
# Function words never carry retrieval signal, but OR-joined they lexically
# match nearly every stored memory ("my", "is", ...), and RRF then hands
# those junk matches enough rank credit to bury the vector ordering
# (measured 2026-07-12: fused top-1 2/8 vs vector-only 8/8 on the
# paraphrase suite). Tokens under 3 chars are dropped by length; this set
# covers the longer ones.
_QUERY_STOPWORDS = {
    "about",
    "again",
    "all",
    "and",
    "any",
    "are",
    "been",
    "being",
    "both",
    "but",
    "can",
    "could",
    "did",
    "does",
    "each",
    "for",
    "from",
    "had",
    "has",
    "have",
    "her",
    "here",
    "hers",
    "him",
    "his",
    "how",
    "into",
    "just",
    "may",
    "might",
    "mine",
    "more",
    "most",
    "must",
    "nor",
    "not",
    "once",
    "only",
    "our",
    "ours",
    "over",
    "own",
    "same",
    "shall",
    "she",
    "should",
    "some",
    "such",
    "than",
    "that",
    "the",
    "their",
    "them",
    "then",
    "there",
    "they",
    "this",
    "too",
    "under",
    "very",
    "was",
    "were",
    "what",
    "when",
    "where",
    "which",
    "who",
    "whom",
    "why",
    "will",
    "with",
    "would",
    "you",
    "your",
    "yours",
}

RELEVANCE_SCHEMA_NAME = "memory_relevance"

RELEVANCE_PROMPT = (
    "Select memories for the user's current request. For a personal recall question "
    "(who/what/where/when/why/how about me, my people, preferences, history, or "
    "plans), include every candidate that plausibly supplies the requested answer; "
    "terse values such as 'Capital One', 'wife', or 'good food' are valid answers, "
    "and recall should favor inclusion when uncertain. For advice, recommendations, "
    "or general questions, include only facts that materially constrain or "
    "personalize the answer, not facts merely about the same person or broad topic. "
    "If the user only states or corrects facts without asking for help, select "
    "nothing. Examples: 'Where do I work?' selects 'Capital One'; 'Why did I build "
    "you?' selects 'to help manage my life'; 'Where should I travel from Falls "
    "Church?' selects 'Lives in Falls Church' but not 'Wife is named Sarah'; 'I work "
    "at Capital One' selects nothing. A question about YOU — the assistant's "
    "name, how the user addresses you, your persona, or a standing instruction "
    "the user gave you — is also a personal recall question, because the user "
    "chose those facts and stored them: 'What is your name?' selects the stored "
    "assistant name. An empty list is correct when no memory is "
    "needed. Return only the required JSON object."
)


def build_relevance_messages(payload: dict) -> list[Message]:
    """Assemble the exact messages ``judge_relevance`` sends to ``chat_structured``.

    Keeping assembly pure makes the structured-output message contract directly
    testable without invoking the model.
    """
    return [
        {"role": "system", "content": RELEVANCE_PROMPT},
        {"role": "user", "content": json.dumps(payload, separators=(",", ":"))},
    ]


def _relevance_schema(memory_ids: list[str]) -> dict[str, object]:
    # No `uniqueItems`: vLLM's grammar backend answers a strict schema carrying
    # it with HTTP 500 and an empty error message, which killed every judged
    # retrieval for a day after the engine swap — silently, because the judge
    # fails open (DECISIONS.md 2026-08-17). It was never load-bearing anyway:
    # the admitted ids become a `set` below, so a repeated id changes nothing.
    # Keywords sent here must be in `harness.llm.schemas.SUPPORTED_KEYWORDS`.
    return {
        "type": "object",
        "properties": {
            "relevant_memory_ids": {
                "type": "array",
                "items": {"type": "string", "enum": memory_ids},
            }
        },
        "required": ["relevant_memory_ids"],
        "additionalProperties": False,
    }


async def judge_relevance(
    llm: LLMProvider,
    *,
    queries: list[str],
    candidates: list[ScoredMemory],
    database: Database | None = None,
    lifecycle: LifecycleSettings | None = None,
    now: datetime | None = None,
) -> list[ScoredMemory]:
    """Use the resident model as a binary admission gate; preserve fused order."""
    if not candidates:
        return []
    lifecycle_enabled = lifecycle is not None and lifecycle.enabled
    instant = now or datetime.now(UTC)
    memory_ids = [item.memory.memory_id for item in candidates]
    labels = provenance_labels(database, [item.memory for item in candidates])
    payload = {
        "queries": queries,
        "candidates": [
            {
                "memory_id": item.memory.memory_id,
                "subject_key": item.memory.subject_key,
                "value": item.memory.value,
                "trust_tier": trust_tier(item.memory),
                "provenance": labels[item.memory.memory_id],
                # §6.2: age and class ride the judge payload as structured
                # fields only while the lifecycle is enabled.
                **(
                    {
                        "age_days": int(age_days(item.memory.created_at, instant)),
                        "validity_class": item.memory.validity_class,
                    }
                    if lifecycle_enabled
                    else {}
                ),
            }
            for item in candidates
        ],
    }
    messages = build_relevance_messages(payload)
    result = await llm.chat_structured(
        messages,
        schema_name=RELEVANCE_SCHEMA_NAME,
        schema=_relevance_schema(memory_ids),
    )
    admitted = set(result.get("relevant_memory_ids", []))
    return [item for item in candidates if item.memory.memory_id in admitted]


@dataclass(frozen=True, slots=True)
class ScoredMemory:
    memory: memories.Memory
    score: float


def trust_tier(memory: memories.Memory) -> str:
    if memory.source_type == "user_statement":
        return "human_confirmed"
    if memory.source_type == "tool_observation":
        return "tool_observed"
    if memory.source_type.startswith("external_"):
        return "external_observed"
    if memory.source_type == "system_inference":
        return "system_inferred"
    return "assistant_claim"


def _provenance_label(memory, artifact=None, source=None) -> str:
    if (
        memory.source_type == "tool_observation"
        and artifact is not None
        and artifact.artifact_type == "calendar_event"
    ):
        return "[tool:gcal]"
    if not memory.source_type.startswith("external_"):
        return "[human]" if memory.source_type == "user_statement" else f"[{memory.source_type}]"
    name = source.name if source is not None else "unknown"
    if memory.source_type == "external_calendar":
        return "[calendar]" if name == "calendar" else f"[calendar:{name}]"
    if memory.source_type == "external_feed":
        return f"[feed:{name}]"
    return f"[document:{name}]"


def _provenance_maps(database: Database, values: list[memories.Memory]):
    artifacts = artifact_store.get_for_memories(database, [memory.memory_id for memory in values])
    sources = ingest_store.sources_for_items(
        database,
        [memory.ingest_item_id for memory in values if memory.ingest_item_id is not None],
    )
    return artifacts, sources


def provenance_labels(database: Database | None, values: list[memories.Memory]) -> dict[str, str]:
    if database is None:
        artifacts, sources = {}, {}
    else:
        artifacts, sources = _provenance_maps(database, values)
    return {
        memory.memory_id: _provenance_label(
            memory,
            artifacts.get(memory.memory_id),
            sources.get(memory.ingest_item_id),
        )
        for memory in values
    }


def provenance_label(database: Database | None, memory: memories.Memory) -> str:
    return provenance_labels(database, [memory])[memory.memory_id]


def context_contents(database: Database, values: list[memories.Memory]) -> dict[str, str]:
    artifacts, sources = _provenance_maps(database, values)
    rendered: dict[str, str] = {}
    for memory in values:
        artifact = artifacts.get(memory.memory_id)
        label = _provenance_label(memory, artifact, sources.get(memory.ingest_item_id))
        prefix = f"{label} " if memory.ingest_item_id else ""
        if memory.source_type == "tool_observation":
            prefix = f"{label} "
        subject = "calendar.event" if artifact is not None else memory.subject_key
        content = f"{prefix}{subject}: {memory.value}"
        if artifact is not None:
            reference = json.dumps(
                artifact_store.reference_metadata(artifact),
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            )
            content += "\n[ARTIFACT REFERENCE trust=tool_observation data_only=true] " + reference
        rendered[memory.memory_id] = content
    return rendered


def context_content(database: Database, memory: memories.Memory) -> str:
    return context_contents(database, [memory])[memory.memory_id]


def _is_expired(value: str | None) -> bool:
    if value is None:
        return False
    try:
        expires = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return True
    return expires <= datetime.now(expires.tzinfo)


def fuse_rankings(rankings: list[list[memories.Memory]], *, rrf_k: int) -> list[ScoredMemory]:
    """Fuse rankings using one-based reciprocal ranks and deterministic tie breaks."""
    if rrf_k <= 0:
        raise ValueError("rrf_k must be positive")
    scores: dict[str, float] = {}
    by_id: dict[str, memories.Memory] = {}
    for ranking in rankings:
        seen: set[str] = set()
        for rank, memory in enumerate(ranking, 1):
            if memory.memory_id in seen:
                continue
            seen.add(memory.memory_id)
            by_id[memory.memory_id] = memory
            scores[memory.memory_id] = scores.get(memory.memory_id, 0.0) + 1 / (rrf_k + rank)

    fused = [
        ScoredMemory(by_id[memory_id], score * _SOURCE_WEIGHT[by_id[memory_id].source_type])
        for memory_id, score in scores.items()
    ]
    return _sort_rankings(fused)


def _sort_rankings(fused: list[ScoredMemory]) -> list[ScoredMemory]:
    """Apply the canonical deterministic fused-ranking order in place."""
    # Stable sorts apply the specified lexicographic ordering while leaving a
    # deterministic ID fallback for otherwise identical records.
    fused.sort(key=lambda item: item.memory.memory_id)
    fused.sort(key=lambda item: item.memory.created_at, reverse=True)
    fused.sort(key=lambda item: _SOURCE_TRUST[item.memory.source_type], reverse=True)
    fused.sort(key=lambda item: item.score, reverse=True)
    return fused


def _passes_hard_filters(
    memory: memories.Memory,
    *,
    subjects: set[str],
    sensitivity: set[str],
    partition: str,
) -> bool:
    """The §6.3 admission filters: eligibility only, never rank or budget."""
    return not (
        memory.tombstoned
        or memory.valid_until is not None
        or _is_expired(memory.expires_at)
        # Only the enabled-gated sweep or an explicit operator action moves a
        # row off 'active', so this filter is inert while [lifecycle].enabled
        # is false (Phase 8 §6.1 exclusion).
        or memory.lifecycle_status != "active"
        # §6.4: retrieval and context assembly see one partition. Rows leave
        # the default partition only by an explicit operator action or the
        # enabled-gated control call, so this is inert while every shipped row
        # is 'personal'.
        or memory.partition != partition
        or not memory.injection_allowed
        or memory.sensitivity not in sensitivity
        or memory.subject_key in subjects
    )


class _Selection:
    """The rows taken so far, and every budget that decides whether one more
    may be. It exists so both selection passes share one subject-dedup set and
    one token total — two passes over separate state would inject a duplicate
    subject or overspend the budget."""

    def __init__(
        self, *, token_budget: int, max_injected: int, sensitivity: set[str], partition: str
    ) -> None:
        self.taken: list[ScoredMemory] = []
        self.subjects: set[str] = set()
        self.used = 0
        self._token_budget = token_budget
        self._max_injected = max_injected
        self._sensitivity = sensitivity
        self._partition = partition

    @property
    def full(self) -> bool:
        return len(self.taken) >= self._max_injected

    def take(self, item: ScoredMemory) -> bool:
        """Take the row if every hard filter and both budgets still allow it."""
        memory = item.memory
        if not _passes_hard_filters(
            memory,
            subjects=self.subjects,
            sensitivity=self._sensitivity,
            partition=self._partition,
        ):
            return False
        cost = estimate_tokens(memory.value)
        if self.used + cost > self._token_budget:
            return False
        self.taken.append(item)
        self.subjects.add(memory.subject_key)
        self.used += cost
        return True


def select_injected(
    scored: list[ScoredMemory],
    *,
    token_budget: int,
    max_injected: int,
    allowed_sensitivity: set[str] | None = None,
    partition: str = "personal",
    max_injected_external: int | None = None,
) -> list[ScoredMemory]:
    """Apply hard filters, per-subject deduplication, and output budgets.

    Two passes, not one. The first honors ``max_injected_external`` and defers
    the external rows over that cap; the second backfills whatever slots the
    first left empty, in fused order, from exactly those deferred rows. The
    cap is therefore a *crowd-out* limit and never a recall limit: a query
    whose only answers are ingested documents still fills every slot with
    them, while a query with human-sourced answers can no longer have them
    displaced by a page the operator once asked Nous to read. §6.3 amendment
    2026-08-18; the Phase 7 §7 "quiet corpus skew" risk, come due.
    """
    if token_budget <= 0 or max_injected <= 0:
        return []
    selection = _Selection(
        token_budget=token_budget,
        max_injected=max_injected,
        sensitivity=(_ALLOWED_SENSITIVITY if allowed_sensitivity is None else allowed_sensitivity),
        partition=partition,
    )
    deferred: list[ScoredMemory] = []
    external = 0
    for item in scored:
        if selection.full:
            break
        is_external = item.memory.source_type in memories.EXTERNAL_SOURCE_TYPES
        if is_external and max_injected_external is not None and external >= max_injected_external:
            # Deferred, not dropped: pass two may still take it. It claims no
            # subject key here, so it cannot dedup a later row out of pass one.
            deferred.append(item)
            continue
        if selection.take(item) and is_external:
            external += 1
    if not deferred:
        return selection.taken
    for item in deferred:
        if selection.full:
            break
        selection.take(item)
    # A backfilled row was appended out of turn; the canonical fused order is
    # what the judge preserves and what the context block renders, so restore
    # it rather than leaving pass two's rows pinned to the end.
    return _sort_rankings(selection.taken)


def _fts_query(query: str) -> str:
    tokens = [
        token
        for token in dict.fromkeys(_QUERY_TOKEN.findall(query))
        if len(token) >= 3 and token.lower() not in _QUERY_STOPWORDS
    ]
    # All-stopword queries produce no lexical arm at all; the vector arm
    # still runs, and an empty ranking is harmless in fusion.
    return " OR ".join(f'"{token}"' for token in tokens)


async def _bounded_sqlite_read(semaphore: asyncio.Semaphore, function, *args):
    async with semaphore:
        return await asyncio.to_thread(function, *args)


async def search(
    database: Database,
    llm: LLMProvider,
    *,
    queries: list[str],
    settings: MemorySettings,
    token_budget: int,
    query_prefix: str = "",
    allowed_sensitivity: set[str] | None = None,
    lifecycle: LifecycleSettings | None = None,
    now: datetime | None = None,
    partition: str = "personal",
) -> list[ScoredMemory]:
    """Run FTS and vector rankings for every query, then fuse and budget them.

    SQLite reads are pipelined around the embedding calls: every lexical arm
    starts first, and each vector arm starts as soon as its (serial) embedding
    is available. Embeddings remain strictly single-flight, while fixed query
    order—not completion order—still defines the RRF input.
    """
    rankings: list[list[memories.Memory]] = []
    admitted_lexically: set[str] = set()
    seen_by_vector: set[str] = set()
    admitted_by_distance: set[str] = set()
    active_queries = [query for query in queries if query.strip()]
    read_slots = asyncio.Semaphore(_MAX_PARALLEL_RETRIEVAL_READS)
    lexical_tasks = [
        asyncio.create_task(
            _bounded_sqlite_read(
                read_slots,
                memories.lexical_rank,
                database,
                _fts_query(query),
                settings.retrieval_k_lexical,
            )
        )
        for query in active_queries
    ]
    vector_tasks: list[asyncio.Task] = []
    try:
        # Deliberately serial: the agent contract permits one active
        # embed/judge/generation call. Vector SQLite work from an earlier query
        # may overlap the next embedding, but embeddings never overlap.
        for query in active_queries:
            embedding = await llm.embed(f"{query_prefix}{query}")
            vector_tasks.append(
                asyncio.create_task(
                    _bounded_sqlite_read(
                        read_slots,
                        memories.vector_matches,
                        database,
                        embedding,
                        settings.retrieval_k_vector,
                    )
                )
            )
        lexical_results = await asyncio.gather(*lexical_tasks)
        vector_results = await asyncio.gather(*vector_tasks)
    except BaseException:
        for pending in [*lexical_tasks, *vector_tasks]:
            pending.cancel()
        await asyncio.gather(*lexical_tasks, *vector_tasks, return_exceptions=True)
        raise

    for lexical_matches, vector_matches in zip(lexical_results, vector_results, strict=True):
        rankings.append(lexical_matches)
        admitted_lexically.update(memory.memory_id for memory in lexical_matches)
        rankings.append([match.memory for match in vector_matches])
        seen_by_vector.update(match.memory.memory_id for match in vector_matches)
        admitted_by_distance.update(
            match.memory.memory_id
            for match in vector_matches
            if settings.max_vector_distance is None
            or match.distance <= settings.max_vector_distance
        )
    fused = fuse_rankings(rankings, rrf_k=settings.rrf_k)
    if lifecycle is not None and lifecycle.enabled:
        # §6.2 recency factor: pure arithmetic over the fused scores, active
        # only while [lifecycle].enabled (a §9 stop line otherwise). Equal
        # age and class means an identical factor, so human-over-external
        # ordering survives the rescore.
        instant = now or datetime.now(UTC)
        fused = [
            ScoredMemory(
                item.memory,
                item.score
                * staleness_factor(
                    item.memory.validity_class,
                    age_days(item.memory.created_at, instant),
                    lifecycle,
                ),
            )
            for item in fused
        ]
        fused = _sort_rankings(fused)
    if settings.max_vector_distance is not None:
        # The distance threshold applies only to the vector arm. A lexical
        # match remains eligible even when it was outside vector top-k or its
        # vector distance exceeded the configured threshold.
        fused = [
            item
            for item in fused
            if item.memory.memory_id in admitted_by_distance
            or (
                item.memory.memory_id in admitted_lexically
                and item.memory.memory_id not in seen_by_vector
            )
        ]
    selected = select_injected(
        fused,
        partition=partition,
        token_budget=token_budget,
        max_injected=settings.max_injected,
        max_injected_external=settings.max_injected_external,
        allowed_sensitivity=allowed_sensitivity,
    )
    if settings.relevance_judge_enabled:
        return await judge_relevance(
            llm,
            database=database,
            queries=queries,
            candidates=selected,
            lifecycle=lifecycle,
            now=now,
        )
    return selected
