"""Commissioning ceremonies against real endpoints.

Auto-marked ``live`` by ``tests/conftest.py`` and deselected from every
default run:

    .venv/bin/pytest -q -m live

These are ceremonies, not regression tests. They run when an integration is
commissioned, when the model or endpoints change, and periodically as a
drift check — never as a merge gate, because a failure here can mean the
network is down.

Each skips with a clear reason when its endpoint or credential is absent. A
ceremony that errors on a missing credential teaches nothing.
"""

from __future__ import annotations

import os

import httpx
import pytest

from harness.config import load
from harness.llm.client import LLMClient, StructuredOutputError, TruncatedOutputError
from harness.llm.schemas import structured_schemas

CONFIG = "config.toml"


@pytest.fixture(scope="module")
def settings():
    try:
        return load(CONFIG)
    except FileNotFoundError:  # pragma: no cover - only on a bare checkout
        pytest.skip(f"{CONFIG} is absent")


def reachable(url: str) -> bool:
    try:
        httpx.get(f"{url}/health", timeout=2.0)
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        try:
            httpx.get(url, timeout=2.0)
        except Exception:  # noqa: BLE001
            return False
    return True


async def test_the_generation_endpoint_answers_with_the_configured_model(settings):
    """Shape and reachability, never content: asserting on what the model
    says would make this a flaky quality test rather than a liveness one."""
    if not reachable(settings.llm.base_url):
        pytest.skip(f"generation endpoint {settings.llm.base_url} is not reachable")

    client = LLMClient(llm=settings.llm, embeddings=settings.embeddings)
    try:
        answer = await client.chat([{"role": "user", "content": "Reply with the word ok."}])
    finally:
        await client.aclose()

    assert isinstance(answer, str)
    assert answer.strip()


async def test_the_generation_endpoint_accepts_every_schema_the_harness_sends(settings):
    """The contract the whole agent depends on, swept over the *real* schemas.

    A toy schema stood here until 2026-08-17 and proved nothing: the engine
    swap to vLLM left `uniqueItems` on the relevance judge answering HTTP 500
    with an empty error message, this ceremony green throughout, and — because
    the judge fails open — every retrieval running unjudged for a day
    (DECISIONS.md 2026-08-17). Only posting each production schema to the
    engine that will serve it can catch the next such keyword, which is why
    this runs after a model, quantization, or serving-engine change.

    Acceptance is the assertion, not content: a schema the backend refuses
    fails the request outright, and what the model *says* under it is
    `evals/`' business.
    """
    if not reachable(settings.llm.base_url):
        pytest.skip(f"generation endpoint {settings.llm.base_url} is not reachable")

    client = LLMClient(llm=settings.llm, embeddings=settings.embeddings)
    rejected: dict[str, str] = {}
    try:
        for name, schema in structured_schemas().items():
            try:
                result = await client.chat_structured(
                    [{"role": "user", "content": "Return the required JSON object."}],
                    schema_name=name,
                    schema=schema,
                    max_output_tokens=256,
                )
            except TruncatedOutputError:
                # The grammar was accepted and ran; this probe's throwaway
                # prompt simply invited a longer document than a probe budget
                # covers. Output budgets are each caller's business.
                continue
            except (httpx.HTTPStatusError, StructuredOutputError) as error:
                # Named per schema: the operator running this is usually
                # mid-deploy, and "one of nine failed" is not diagnosable.
                rejected[name] = repr(error)
                continue
            assert isinstance(result, dict), f"{name} did not decode to an object"
    finally:
        await client.aclose()

    assert rejected == {}, f"the engine refused these schemas: {rejected}"


async def test_the_embedding_endpoint_returns_the_configured_dimension(settings):
    """A dimension mismatch here is what silently poisons the vector index,
    so it is worth a real round trip after any embedding-model change."""
    if not reachable(settings.embeddings.base_url):
        pytest.skip(f"embedding endpoint {settings.embeddings.base_url} is not reachable")

    client = LLMClient(llm=settings.llm, embeddings=settings.embeddings)
    try:
        vector = await client.embed("Project Alpha uses Postgres")
    finally:
        await client.aclose()

    assert len(vector) == settings.embeddings.dimension
    assert all(isinstance(value, float) for value in vector)


async def test_embeddings_are_stable_across_two_calls(settings):
    """Retrieval assumes the same text embeds the same way. A server
    configured with a nonzero temperature or a changed pooling mode breaks
    that silently."""
    if not reachable(settings.embeddings.base_url):
        pytest.skip(f"embedding endpoint {settings.embeddings.base_url} is not reachable")

    client = LLMClient(llm=settings.llm, embeddings=settings.embeddings)
    try:
        first = await client.embed("a stable probe sentence")
        second = await client.embed("a stable probe sentence")
    finally:
        await client.aclose()

    assert first == pytest.approx(second, abs=1e-6)


@pytest.mark.parametrize("provider", ["exa", "firecrawl"])
def test_a_provider_credential_is_present_before_commissioning(provider):
    """The read/write/verify ceremony for each provider is run by hand
    against a disposable resource — it is not automated here, because a
    write ceremony that runs unattended eventually writes to something real.

    What is automated is the precondition: commissioning cannot be declared
    done while the credential is absent.
    """
    variable = f"{provider.upper()}_API_KEY"
    if variable not in os.environ:
        pytest.skip(f"{variable} is not set; {provider} is not commissioned here")

    assert os.environ[variable].strip()
