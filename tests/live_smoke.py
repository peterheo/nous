from __future__ import annotations

import pytest

from harness.config import load
from harness.llm.client import LLMClient


@pytest.mark.live
@pytest.mark.asyncio
async def test_configured_llama_servers_are_reachable():
    settings = load()
    client = LLMClient(settings.llm, settings.embeddings)

    response = await client.chat([{"role": "user", "content": "Reply with: live ok"}])
    embedding = await client.embed("live smoke embedding")

    assert response.strip()
    assert len(embedding) == settings.embeddings.dimension
