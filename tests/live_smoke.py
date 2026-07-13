from __future__ import annotations

import httpx
import pytest

from harness.config import load
from harness.context.assemble import ContextItem, assemble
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


@pytest.mark.live
def test_chat_template_renders_every_context_block():
    # The Qwen3.6 template silently dropped every system message after the
    # first two, which made all retrieved memories invisible in real
    # sessions (found 2026-07-13). This renders a fully populated assembled
    # context through the live server's template and requires every block's
    # sentinel to survive — it must fail loudly on any future model or
    # template swap that eats context blocks again.
    settings = load()
    sentinels = {
        "core": "CORE_SENTINEL_7f3a",
        "summary": "SUMMARY_SENTINEL_7f3a",
        "retrieved_a": "RETRIEVED_A_SENTINEL_7f3a",
        "retrieved_b": "RETRIEVED_B_SENTINEL_7f3a",
        "observation": "OBSERVATION_SENTINEL_7f3a",
        "request": "REQUEST_SENTINEL_7f3a",
    }
    messages = assemble(
        settings=settings.context,
        system_prompt="You are a test harness.",
        core_memory=ContextItem("core_memory", "core_1", sentinels["core"]),
        session_summary=ContextItem("session_summary", "sum_1", sentinels["summary"]),
        recent_turns=[
            {"role": "user", "content": "prior user turn"},
            {"role": "assistant", "content": "prior assistant turn"},
        ],
        retrieved_memories=[
            ContextItem("retrieved_memory", "mem_1", sentinels["retrieved_a"]),
            ContextItem("retrieved_memory", "mem_2", sentinels["retrieved_b"]),
        ],
        tool_observations=[ContextItem("tool_observation", "tool_1", sentinels["observation"])],
        current_request=sentinels["request"],
    )

    response = httpx.post(
        f"{settings.llm.base_url}/apply-template", json={"messages": messages}, timeout=30
    )
    response.raise_for_status()
    prompt = response.json()["prompt"]
    missing = [name for name, sentinel in sentinels.items() if sentinel not in prompt]
    assert not missing, f"chat template dropped context blocks: {missing}"
