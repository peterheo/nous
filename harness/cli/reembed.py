"""Rebuild the vector index after an embedding-model change and re-embed the store.

Usage: python -m harness.cli.reembed [--config config.toml] [--database harness.db]

Drops `memories_vec`, recreates it at the configured dimension, then embeds
every current memory through the configured embedding endpoint with the
configured document prefix. Restart the harness service afterwards so it
picks up the new [embeddings] configuration.
"""

from __future__ import annotations

import argparse
import asyncio

from harness.config import load
from harness.llm.client import LLMClient
from harness.store import db, memories


async def _run(config_path: str, database_path: str) -> None:
    settings = load(config_path)
    database = db.Database(database_path)
    db.rebuild_vector(database, settings.embeddings.dimension)
    client = LLMClient(settings.llm, settings.embeddings)
    count = 0
    for memory in memories.list_current(database):
        embedding = await client.embed(f"{settings.embeddings.document_prefix}{memory.value}")
        memories.write_embedding(
            database, memory.memory_id, embedding, dimension=settings.embeddings.dimension
        )
        count += 1
    print(
        f"rebuilt memories_vec at {settings.embeddings.dimension} dims; "
        f"re-embedded {count} current memories"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild and re-embed the vector index.")
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("--database", default="harness.db")
    args = parser.parse_args()
    asyncio.run(_run(args.config, args.database))


if __name__ == "__main__":
    main()
