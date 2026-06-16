"""Memory storage: Qdrant vector DB + SQLite FTS5."""

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from src.config import get_config


class MemoryStore:
    """Hybrid memory storage with vector and keyword search."""

    def __init__(self):
        mem_config = get_config().section("memory")
        qdrant_cfg = mem_config.get("qdrant", {})
        bm25_cfg = mem_config.get("bm25", {})

        self._qdrant_path = qdrant_cfg.get("path", "./data/qdrant")
        Path(self._qdrant_path).mkdir(parents=True, exist_ok=True)
        self._qdrant = QdrantClient(path=self._qdrant_path)
        self._vector_size = qdrant_cfg.get("vector_size", 768)
        self._top_k = qdrant_cfg.get("top_k", 20)

        self._bm25_path = Path(bm25_cfg.get("db_path", "./data/memory.db"))
        self._bm25_path.parent.mkdir(parents=True, exist_ok=True)
        self._bm25_top_k = bm25_cfg.get("top_k", 20)
        self._init_sqlite()
        self._init_qdrant()

    def _init_sqlite(self):
        with sqlite3.connect(str(self._bm25_path)) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_chunks (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata JSON,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts
                USING fts5(content, content='memory_chunks.content')
            """)
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS fts_insert
                AFTER INSERT ON memory_chunks
                BEGIN
                    INSERT INTO memory_fts(rowid, content)
                    VALUES (NEW.rowid, NEW.content);
                END
            """)
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS fts_delete
                AFTER DELETE ON memory_chunks
                BEGIN
                    INSERT INTO memory_fts(memory_fts, rowid, content)
                    VALUES ('delete', OLD.rowid, OLD.content);
                END
            """)
            conn.commit()

    def _init_qdrant(self):
        collections = [c.name for c in self._qdrant.get_collections().collections]
        for name in ("episodic", "semantic"):
            if name not in collections:
                self._qdrant.create_collection(
                    collection_name=name,
                    vectors_config=VectorParams(size=self._vector_size, distance=Distance.COSINE),
                )

    def add_chunk(self, chunk_id: str, chunk_type: str, content: str,
                  metadata: dict[str, Any], vector: np.ndarray,
                  collection: str = "episodic"):
        with sqlite3.connect(str(self._bm25_path)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO memory_chunks (id, type, content, metadata) VALUES (?, ?, ?, ?)",
                (chunk_id, chunk_type, content, json.dumps(metadata)),
            )
            conn.commit()

        self._qdrant.upsert(
            collection_name=collection,
            points=[PointStruct(id=chunk_id, vector=vector.tolist(), payload={
                "type": chunk_type,
                "content": content,
                "metadata": metadata,
            })],
        )

    def search_vector(self, query_vector: np.ndarray, collection: str = "episodic") -> list[dict]:
        results = self._qdrant.search(
            collection_name=collection,
            query_vector=query_vector.tolist(),
            limit=self._top_k,
        )
        return [
            {"id": hit.id, "score": hit.score, "payload": hit.payload}
            for hit in results
        ]

    def search_bm25(self, query: str) -> list[dict]:
        with sqlite3.connect(str(self._bm25_path)) as conn:
            rows = conn.execute(
                "SELECT m.id, m.type, m.content, m.metadata, rank "
                "FROM memory_fts m_fts "
                "JOIN memory_chunks m ON m.rowid = m_fts.rowid "
                "WHERE m_fts MATCH ? "
                "ORDER BY rank LIMIT ?",
                (query, self._bm25_top_k),
            ).fetchall()
            return [
                {
                    "id": row[0], "type": row[1], "content": row[2],
                    "metadata": json.loads(row[3]) if row[3] else {},
                    "bm25_rank": idx + 1,
                }
                for idx, row in enumerate(rows)
            ]

    def get_chunk(self, chunk_id: str) -> dict | None:
        with sqlite3.connect(str(self._bm25_path)) as conn:
            row = conn.execute(
                "SELECT id, type, content, metadata FROM memory_chunks WHERE id = ?",
                (chunk_id,),
            ).fetchone()
        if row:
            return {"id": row[0], "type": row[1], "content": row[2], "metadata": json.loads(row[3])}
        return None


memory_store: MemoryStore | None = None


def get_memory_store() -> MemoryStore:
    global memory_store
    if memory_store is None:
        memory_store = MemoryStore()
    return memory_store
