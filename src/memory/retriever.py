"""Hybrid memory retrieval: vector + BM25 + RRF fusion + cross-encoder rerank."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from src.config import get_config
from .embedding import get_embedding_model
from .reranker import get_reranker
from .store import get_memory_store


@dataclass
class MemoryChunk:
    id: str
    content: str
    score: float
    type: str = "episodic"
    metadata: dict[str, Any] = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = {}


class HybridRetriever:
    """Orchestrates hybrid search with dynamic thresholds per tier."""

    RRF_K = 60

    def __init__(self):
        self._store = get_memory_store()
        self._embedder = get_embedding_model()
        self._reranker = get_reranker()

        mem_config = get_config().section("memory")
        self._thresholds = mem_config.get("thresholds", {})
        self._weights = mem_config.get("truncation_weights", {})
        self._inject_count = mem_config.get("reranker", {}).get("top_k", 5)

    def retrieve(self, query: str, tier: str = "standard",
                 active_goal: str = "") -> list[MemoryChunk]:
        if not query.strip():
            return []

        query_vec = self._embedder.encode_single(query)
        vec_results = self._store.search_vector(query_vec, collection="episodic")
        bm25_results = self._store.search_bm25(query)

        fused = self._rrf_fuse(vec_results, bm25_results)
        ranked = sorted(fused.items(), key=lambda x: x[1], reverse=True)

        documents = [item["content"] for _, item in ranked]
        if not documents:
            return []

        ce_scores = self._reranker.rerank(query, documents)

        chunks = []
        for (idx, _score), (ce_score, item) in zip(ranked, zip(ce_scores, [d for _, d in ranked])):
            chunks.append((idx, item, ce_score))

        threshold = self._thresholds.get(tier, 0.60)
        passed = [(idx, item, ce) for idx, item, ce in chunks if ce >= threshold]

        if active_goal:
            passed = self._score_by_goal(passed, query, active_goal)

        passed.sort(key=lambda x: x[2], reverse=True)
        return [
            MemoryChunk(
                id=item.get("id", item.get("payload", {}).get("id", str(i))),
                content=item.get("content", item.get("payload", {}).get("content", "")),
                score=round(ce, 4),
                type=item.get("type", item.get("payload", {}).get("type", "episodic")),
                metadata=item.get("metadata", item.get("payload", {}).get("metadata", {})),
            )
            for i, (_, item, ce) in enumerate(passed[:self._inject_count])
        ]

    def _rrf_fuse(self, vec_results: list[dict], bm25_results: list[dict]) -> dict[str, Any]:
        vec_map = {r["id"]: {"rank": idx + 1, **r} for idx, r in enumerate(vec_results)}
        bm25_map = {r["id"]: {"rank": r.get("bm25_rank", idx + 1), **r} for idx, r in enumerate(bm25_results)}

        all_ids = set(vec_map.keys()) | set(bm25_map.keys())
        fused: dict[str, Any] = {}

        for doc_id in all_ids:
            score = 0.0
            merged = {}
            if doc_id in vec_map:
                score += 1 / (self.RRF_K + vec_map[doc_id]["rank"])
                merged = vec_map[doc_id].copy()
            if doc_id in bm25_map:
                score += 1 / (self.RRF_K + bm25_map[doc_id]["rank"])
                if doc_id not in vec_map:
                    merged = bm25_map[doc_id].copy()
                else:
                    merged.update({"bm25_rank": bm25_map[doc_id].get("bm25_rank")})
            fused[doc_id] = {"score": score, **merged}

        return fused

    def _score_by_goal(self, chunks: list[tuple], query: str, goal: str) -> list[tuple]:
        alpha = self._weights.get("cross_encoder", 0.5)
        beta = self._weights.get("recency", 0.3)
        gamma = self._weights.get("goal_relevance", 0.2)

        goal_vec = self._embedder.encode_single(goal)

        scored = []
        for idx, item, ce_score in chunks:
            recency = 1.0
            meta = item.get("metadata", {})
            if "created_at" in meta:
                try:
                    created = datetime.fromisoformat(meta["created_at"])
                    days = (datetime.utcnow() - created).days
                    decay_days = self._weights.get("recency_decay_days", 30)
                    recency = math.exp(-days / decay_days)
                except (ValueError, TypeError):
                    pass

            goal_sim = 0.5
            if "payload" in item and "vector" in item["payload"]:
                item_vec = np.array(item["payload"]["vector"])
                if len(item_vec) == len(goal_vec):
                    goal_sim = float(np.dot(goal_vec, item_vec) /
                                     (np.linalg.norm(goal_vec) * np.linalg.norm(item_vec) + 1e-8))

            hybrid = alpha * ce_score + beta * recency + gamma * goal_sim
            scored.append((idx, item, hybrid))

        return scored


retriever: HybridRetriever | None = None


def get_retriever() -> HybridRetriever:
    global retriever
    if retriever is None:
        retriever = HybridRetriever()
    return retriever
