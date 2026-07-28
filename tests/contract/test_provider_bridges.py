"""Provider bridges against a fake provider (invariants 1–5).

Two directions per bridge: the request we build, and the observation we
normalize a response into. The request half is the one a live test cannot
check cheaply and the half that silently breaks when a provider changes.
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

# Imported the way the bridges import each other — as top-level modules with
# `servers/` on sys.path (see conftest.py). Going through the `servers`
# package instead would create a second copy of `http_bridge`, and its
# exception classes would not be the ones the bridges actually raise.
import exa_bridge
import firecrawl_bridge
import pytest
from http_bridge import BridgeError, UpstreamHTTPError, base_origin, redact

CREDENTIAL = "sk-live-abcdef0123456789"


class FakeProvider:
    """A real socket server, because the bridges use urllib rather than an
    injectable client. ``poll_interval`` is deliberately small: the default
    0.5 s once cost the old suite 10.7 s of a 28 s run in teardown alone."""

    def __init__(self, handler):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler's interface
                length = int(self.headers.get("content-length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.requests.append(
                    {"path": self.path, "body": body, "headers": dict(self.headers)}
                )
                status, payload = handler(body)
                encoded = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, *_args):
                return

        self.requests: list[dict] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_exc):
        self._server.shutdown()
        self._thread.join(timeout=5)
        self._server.server_close()

    @property
    def origin(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"


@pytest.fixture(autouse=True)
def credential(monkeypatch):
    monkeypatch.setenv("MCP_CREDENTIAL", CREDENTIAL)


def config(origin, **extra):
    """The bridges take their upstream origin as ``--base``."""
    import argparse

    return argparse.Namespace(base=origin, **extra)


# --------------------------------------------------------------------------
# Request construction
# --------------------------------------------------------------------------


def test_the_exa_search_request_is_built_as_the_provider_expects():
    """The half a live test cannot check cheaply, and the half that breaks
    silently when a provider renames a field."""
    with FakeProvider(lambda body: (200, {"results": []})) as provider:
        exa_bridge.tool_search(config(provider.origin), {"query": "sqlite-vec benchmarks"})

        (request,) = provider.requests

    assert request["path"] == "/search"
    assert request["body"]["query"] == "sqlite-vec benchmarks"
    assert isinstance(request["body"]["numResults"], int)


def test_the_credential_travels_in_a_header_and_never_in_the_body():
    with FakeProvider(lambda body: (200, {"results": []})) as provider:
        exa_bridge.tool_search(config(provider.origin), {"query": "anything"})

        (request,) = provider.requests

    assert CREDENTIAL not in json.dumps(request["body"])
    assert any(CREDENTIAL in value for value in request["headers"].values())


# --------------------------------------------------------------------------
# Response normalization
# --------------------------------------------------------------------------


def test_a_provider_response_normalizes_to_the_harness_observation_shape():
    """Field naming is the provider's business. Downstream code reads one
    shape, whatever came back."""
    payload = {
        "results": [
            {
                "title": "A page",
                "url": "https://example.test/a",
                "publishedDate": "2026-01-01",
                "author": "Someone",
                "score": 0.5,
                "unexpectedProviderField": "ignored",
            }
        ]
    }

    with FakeProvider(lambda body: (200, payload)) as provider:
        _rendered, value = exa_bridge.tool_search(config(provider.origin), {"query": "x"})

    (result,) = value["results"]
    assert set(result) == {"author", "published_date", "score", "title", "url"}
    assert result["published_date"] == "2026-01-01"
    assert "unexpectedProviderField" not in result


def test_an_unexpected_response_shape_fails_cleanly_rather_than_half_populating():
    """A half-populated observation is worse than no observation: it looks
    like evidence."""
    with FakeProvider(lambda body: (200, {"results": "not a list"})) as provider:
        with pytest.raises(BridgeError, match="upstream_invalid_shape"):
            exa_bridge.tool_search(config(provider.origin), {"query": "x"})


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_an_upstream_error_becomes_a_fixed_reason_carrying_no_provider_body(status):
    """An upstream error body is the most likely place for a credential to
    be echoed back, so it never passes through."""
    body = {"error": f"invalid key {CREDENTIAL}", "detail": "internal hostnames here"}

    with FakeProvider(lambda _: (status, body)) as provider:
        with pytest.raises(UpstreamHTTPError) as caught:
            exa_bridge.tool_search(config(provider.origin), {"query": "x"})

    assert str(caught.value) == f"upstream_http_error:{status}"
    assert CREDENTIAL not in str(caught.value)
    assert "internal hostnames" not in str(caught.value)


def test_a_credential_echoed_inside_a_successful_response_is_redacted():
    payload = {"results": [{"title": f"key {CREDENTIAL}", "url": "https://example.test/a"}]}

    with FakeProvider(lambda _: (200, payload)) as provider:
        rendered, value = exa_bridge.tool_search(config(provider.origin), {"query": "x"})

    assert CREDENTIAL not in rendered
    assert CREDENTIAL not in json.dumps(value)
    assert "[REDACTED]" in rendered


def test_the_firecrawl_bridge_normalizes_a_scrape_the_same_way():
    payload = {"data": {"markdown": "# A page\n\nBody text.", "metadata": {"title": "A page"}}}

    with FakeProvider(lambda _: (200, payload)) as provider:
        rendered, _value = firecrawl_bridge.tool_scrape(
            config(provider.origin), {"url": "https://example.test/a"}
        )

    assert "A page" in rendered
    assert CREDENTIAL not in rendered


# --------------------------------------------------------------------------
# Shared bridge policy
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "origin",
    [
        "https://user:pass@api.example.test",  # credentials in the origin
        "https://api.example.test/path",  # a path
        "https://api.example.test?q=1",  # a query
        "http://api.example.test",  # plain HTTP to a non-loopback host
        "ftp://api.example.test",
    ],
)
def test_a_bridge_refuses_a_malformed_or_insecure_origin(origin):
    import argparse

    with pytest.raises(argparse.ArgumentTypeError):
        base_origin(origin, message="invalid base url")


def test_redaction_reaches_every_level_of_a_nested_response():
    """A credential nested in a list inside a dict is still a credential."""
    nested = {
        "results": [{"snippets": [f"token {CREDENTIAL}"], "meta": {"key": CREDENTIAL}}],
        "top": CREDENTIAL,
    }

    cleaned = redact(nested, (CREDENTIAL,))

    assert CREDENTIAL not in json.dumps(cleaned)
    assert cleaned["results"][0]["meta"]["key"] == "[REDACTED]"


def test_an_absent_credential_does_not_blank_out_the_whole_response():
    """Redacting on an empty secret would replace every empty string."""
    assert redact({"title": "A page"}, ("",)) == {"title": "A page"}


def test_the_nous_status_bridge_reports_without_reaching_the_network():
    """The one bridge with no provider: it must stay local."""
    import nous_status

    assert not hasattr(nous_status, "_post")
    assert "urlopen" not in nous_status.__dict__
    assert os.environ.get("MCP_CREDENTIAL") == CREDENTIAL
