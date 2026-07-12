"""Hybrid FTS/vector retrieval with reciprocal-rank fusion and hard policy filters."""

from __future__ import annotations

import re
from dataclasses import dataclass

from harness.config import MemorySettings, estimate_tokens
from harness.llm.client import LLMProvider
from harness.store import memories
from harness.store.db import Database

_SOURCE_TRUST = {
    "assistant_claim": 1,
    "system_inference": 2,
    "tool_observation": 3,
    "user_statement": 4,
}
_ALLOWED_SENSITIVITY = {"public", "personal"}
_QUERY_TOKEN = re.compile(r"\w+", re.UNICODE)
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


@dataclass(frozen=True, slots=True)
class ScoredMemory:
    memory: memories.Memory
    score: float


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

    fused = [ScoredMemory(by_id[memory_id], score) for memory_id, score in scores.items()]
    # Stable sorts apply the specified lexicographic ordering while leaving a
    # deterministic ID fallback for otherwise identical records.
    fused.sort(key=lambda item: item.memory.memory_id)
    fused.sort(key=lambda item: item.memory.created_at, reverse=True)
    fused.sort(key=lambda item: _SOURCE_TRUST[item.memory.source_type], reverse=True)
    fused.sort(key=lambda item: item.score, reverse=True)
    return fused


def select_injected(
    scored: list[ScoredMemory],
    *,
    token_budget: int,
    max_injected: int,
    allowed_sensitivity: set[str] | None = None,
) -> list[ScoredMemory]:
    """Apply hard filters, per-subject deduplication, and output budgets."""
    if token_budget <= 0 or max_injected <= 0:
        return []
    sensitivity = _ALLOWED_SENSITIVITY if allowed_sensitivity is None else allowed_sensitivity
    selected: list[ScoredMemory] = []
    subjects: set[str] = set()
    used = 0
    for item in scored:
        memory = item.memory
        if (
            memory.tombstoned
            or memory.valid_until is not None
            or memory.sensitivity not in sensitivity
            or memory.subject_key in subjects
        ):
            continue
        cost = estimate_tokens(memory.value)
        if used + cost > token_budget:
            break
        selected.append(item)
        subjects.add(memory.subject_key)
        used += cost
        if len(selected) >= max_injected:
            break
    return selected


def _fts_query(query: str) -> str:
    tokens = [
        token
        for token in dict.fromkeys(_QUERY_TOKEN.findall(query))
        if len(token) >= 3 and token.lower() not in _QUERY_STOPWORDS
    ]
    # All-stopword queries produce no lexical arm at all; the vector arm
    # still runs, and an empty ranking is harmless in fusion.
    return " OR ".join(f'"{token}"' for token in tokens)


async def search(
    database: Database,
    llm: LLMProvider,
    *,
    queries: list[str],
    settings: MemorySettings,
    token_budget: int,
    query_prefix: str = "",
) -> list[ScoredMemory]:
    """Run FTS and vector rankings for every query, then fuse and budget them."""
    rankings: list[list[memories.Memory]] = []
    for query in queries:
        if not query.strip():
            continue
        lexical_query = _fts_query(query)
        rankings.append(
            memories.lexical_rank(database, lexical_query, settings.retrieval_k_lexical)
        )
        # The prefix is an embedding-model task marker; it never reaches FTS.
        embedding = await llm.embed(f"{query_prefix}{query}")
        rankings.append(memories.vector_rank(database, embedding, settings.retrieval_k_vector))
    fused = fuse_rankings(rankings, rrf_k=settings.rrf_k)
    return select_injected(
        fused,
        token_budget=token_budget,
        max_injected=settings.max_injected,
    )
