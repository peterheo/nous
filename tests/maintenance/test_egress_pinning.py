"""Plan items 1.1 and 3.2: the socket goes to the vetted address, once per client.

The private-IP check and the actual connection used to resolve the name
independently. Between the two lookups an allowlisted host could change its
answer — the classic DNS-rebinding move — and land the request on the tailnet
or on the unauthenticated API at 127.0.0.1.
"""

from __future__ import annotations

import socket

import httpx
import pytest

from harness.config import EgressSettings, EmbeddingSettings, LLMSettings
from harness.llm.client import LLMClient
from harness.tools.egress import EgressDenied, EgressExecutor

HOST = "api.example.com"
PUBLIC = "93.184.216.34"
PRIVATE = "127.0.0.1"
URL = f"https://{HOST}/value"


def _answer(address: str) -> list[tuple]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))]


@pytest.fixture
def seen() -> list[httpx.Request]:
    return []


def _executor(database, seen, addresses):
    """An executor whose resolver hands out ``addresses`` one call at a time."""
    answers = iter(addresses)

    def resolver(_host: str, _port: int) -> list[tuple]:
        return _answer(next(answers))

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    return EgressExecutor(
        database,
        EgressSettings(enabled=True, allowed_hosts=(HOST,)),
        transport=httpx.MockTransport(handle),
        resolver=resolver,
    )


async def test_the_connection_targets_the_vetted_address(database, seen):
    executor = _executor(database, seen, [PUBLIC])

    response = await executor.request("GET", URL, declared_hosts=(HOST,), trace_id="trace_test")

    assert response.status_code == 200
    (request,) = seen
    assert request.url.host == PUBLIC, "the socket must target the address that was checked"
    assert request.url.path == "/value"
    # The name still travels: virtual hosting and certificate verification both
    # depend on it.
    assert request.headers["host"] == HOST
    assert request.extensions["sni_hostname"] == HOST


async def test_a_rebinding_answer_never_reaches_the_socket(database, seen):
    """First answer public, second private: use the first, or deny — never the second."""
    executor = _executor(database, seen, [PUBLIC, PRIVATE])

    await executor.request("GET", URL, declared_hosts=(HOST,), trace_id="trace_test")
    with pytest.raises(EgressDenied, match="private_address"):
        await executor.request("GET", URL, declared_hosts=(HOST,), trace_id="trace_test")

    assert [request.url.host for request in seen] == [PUBLIC]


async def test_the_authorized_port_is_preserved_when_pinning(database, seen):
    executor = _executor(database, seen, [PUBLIC])

    await executor.request(
        "GET", f"https://{HOST}:8443/value", declared_hosts=(HOST,), trace_id="trace_test"
    )

    (request,) = seen
    assert (request.url.host, request.url.port) == (PUBLIC, 8443)
    assert request.headers["host"] == f"{HOST}:8443"


async def test_the_egress_client_is_built_once(database, seen):
    executor = _executor(database, seen, [PUBLIC, PUBLIC])

    await executor.request("GET", URL, declared_hosts=(HOST,), trace_id="trace_test")
    first = executor._http_client()
    await executor.request("GET", URL, declared_hosts=(HOST,), trace_id="trace_test")

    assert executor._http_client() is first
    await executor.aclose()
    assert executor._http_client() is not first


async def test_the_llm_client_reuses_one_connection_pool_per_server():
    posts: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        posts.append(request)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "hi"}}], "data": [{"embedding": [0.0]}]},
        )

    client = LLMClient(LLMSettings(), EmbeddingSettings(), transport=httpx.MockTransport(handle))

    await client.chat([{"role": "user", "content": "x"}])
    generation = client._client_for(LLMSettings().base_url)
    await client.chat([{"role": "user", "content": "y"}])
    await client.embed("x")

    assert client._client_for(LLMSettings().base_url) is generation
    assert len(client._clients) == 2, "one pool per server, not one per call"
    await client.aclose()
    assert client._clients == {}


async def test_one_transport_blip_is_retried_but_a_status_error_is_not():
    attempts = {"chat": 0, "embed": 0}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/embeddings"):
            attempts["embed"] += 1
            raise httpx.ConnectError("connection refused", request=request)
        attempts["chat"] += 1
        if attempts["chat"] == 1:
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})

    client = LLMClient(LLMSettings(), EmbeddingSettings(), transport=httpx.MockTransport(handle))

    assert await client.chat([{"role": "user", "content": "x"}]) == "hi"
    assert attempts["chat"] == 2

    # The embed call inside the retrieval deadline fails fast, once.
    with pytest.raises(httpx.ConnectError):
        await client.embed("x")
    assert attempts["embed"] == 1
    await client.aclose()


async def test_http_status_errors_are_never_retried():
    attempts = {"n": 0}

    def handle(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(503)

    client = LLMClient(LLMSettings(), EmbeddingSettings(), transport=httpx.MockTransport(handle))

    with pytest.raises(httpx.HTTPStatusError):
        await client.chat([{"role": "user", "content": "x"}])
    assert attempts["n"] == 1
    await client.aclose()
