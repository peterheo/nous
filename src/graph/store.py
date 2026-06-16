"""Knowledge Graph Store - Phase 3 component (SQLite adjacency tables)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from src.config import get_config


class GraphStore:
    """Lightweight embedded graph database using SQLite adjacency tables."""

    def __init__(self):
        config = get_config().section("graph")
        self._db_path = Path(config.get("db_path", "./data/graph.db"))
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(str(self._db_path)) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS entities (
                    id TEXT PRIMARY KEY,
                    type TEXT,
                    name TEXT,
                    properties JSON,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS relationships (
                    id TEXT PRIMARY KEY,
                    from_id TEXT REFERENCES entities(id),
                    to_id TEXT REFERENCES entities(id),
                    relation TEXT,
                    weight REAL DEFAULT 1.0,
                    evidence_episode TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()

    def add_entity(self, entity_id: str, entity_type: str, name: str,
                   properties: dict[str, Any] | None = None):
        with sqlite3.connect(str(self._db_path)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO entities (id, type, name, properties, updated_at) VALUES (?, ?, ?, ?, ?)",
                (entity_id, entity_type, name, json.dumps(properties or {}), datetime.utcnow().isoformat()),
            )
            conn.commit()

    def add_relationship(self, rel_id: str, from_id: str, to_id: str,
                         relation: str, weight: float = 1.0, evidence: str | None = None):
        with sqlite3.connect(str(self._db_path)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO relationships (id, from_id, to_id, relation, weight, evidence_episode) VALUES (?, ?, ?, ?, ?, ?)",
                (rel_id, from_id, to_id, relation, weight, evidence),
            )
            conn.commit()

    def query_edges(self, entity_id: str, max_hops: int = 2, max_edges: int = 10) -> list[dict]:
        # Phase 3: implement 2-hop BFS with weight-based selection
        return []


graph_store: GraphStore | None = None


def get_graph_store() -> GraphStore:
    global graph_store
    if graph_store is None:
        graph_store = GraphStore()
    return graph_store
