"""Provider bridges against a fake provider (invariants 1–5).

Two directions per bridge: the request we build, and the observation we
normalize a response into. The request half is the one a live test cannot
check cheaply and the half that silently breaks when a provider changes.

Over the directory's 15-function budget by the two calendar-pagination cases
at the end, which hold invariant 1 in the form a single-page read broke: a
normalized observation must report whether the provider had more to give.
`task_e1b96871` (2026-07-31) answered a week-long window with its first four
days and flagged the answer complete, so Friday was reported as empty.

And by the two Exa contents cases, which hold invariants 1 and 2 in the form
a side channel broke them: a provider that reports a per-item failure beside
a 200 must become a named failure, not a bad shape, and a fetch must prefer
freshness rather than require it. `task_64b8ac4a` (2026-07-31) could not read
pages Exa was holding perfectly good text for.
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
import gcal_bridge
import pytest
import search_bridge
from http_bridge import BridgeError, UpstreamHTTPError, base_origin, redact

CREDENTIAL = "sk-live-abcdef0123456789"
REFRESH_TOKEN = "1//refresh-abcdef0123456789"
ACCESS_TOKEN = "ya29.access-abcdef0123456789"
EVENT_ID = "abc123def456"


class FakeProvider:
    """A real socket server, because the bridges use urllib rather than an
    injectable client. ``poll_interval`` is deliberately small: the default
    0.5 s once cost the old suite 10.7 s of a 28 s run in teardown alone."""

    def __init__(self, handler):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self, body):
                status, payload = handler(body)
                encoded = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler's interface
                length = int(self.headers.get("content-length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.requests.append(
                    {
                        "path": self.path,
                        "body": body,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                    }
                )
                self._reply(body)

            def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler's interface
                """The search worker is a GET; the query rides in the URL."""
                outer.requests.append(
                    {
                        "path": self.path,
                        "body": {},
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                    }
                )
                self._reply({})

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


class FakeCalendar(FakeProvider):
    """Google's token endpoint and Calendar v3 on one loopback origin.

    Inherits the socket lifecycle but not the request handling: Calendar
    speaks a different protocol from the search providers — a form-encoded
    OAuth refresh first, then REST paths where the method carries the meaning
    and a success can have no body at all.
    """

    def __init__(self, respond):  # noqa: D107 - replaces, not extends, the base handler
        outer = self

        def reply(handler, status, body):
            handler.send_response(status)
            handler.send_header("content-length", str(len(body)))
            if body:
                handler.send_header("content-type", "application/json")
            handler.end_headers()
            handler.wfile.write(body)

        class Handler(BaseHTTPRequestHandler):
            def _write(self, method):
                """A calendar write: the OAuth refresh has its own path."""
                length = int(self.headers.get("content-length", 0))
                outer.requests.append(
                    {
                        "method": method,
                        "path": self.path,
                        "body": self.rfile.read(length).decode(),
                        "headers": outer.headers(self),
                    }
                )
                if self.path.startswith("/token"):
                    token = {"access_token": ACCESS_TOKEN, "expires_in": 3600}
                    reply(self, 200, json.dumps(token).encode())
                    return
                status, body = respond()
                reply(self, status, body)

            def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler's interface
                self._write("POST")

            def do_PATCH(self):  # noqa: N802 - BaseHTTPRequestHandler's interface
                self._write("PATCH")

            def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler's interface
                outer.requests.append(
                    {"method": "GET", "path": self.path, "headers": outer.headers(self)}
                )
                status, body = respond()
                reply(self, status, body)

            def do_DELETE(self):  # noqa: N802 - BaseHTTPRequestHandler's interface
                outer.requests.append(
                    {
                        "method": "DELETE",
                        "path": self.path,
                        "body": "",
                        "headers": outer.headers(self),
                    }
                )
                status, body = respond()
                reply(self, status, body)

            def log_message(self, *_args):
                return

        self.requests: list[dict] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )

    @staticmethod
    def headers(handler) -> dict[str, str]:
        """Lowercased: urllib picks the casing, and these assertions name headers."""
        return {name.lower(): value for name, value in handler.headers.items()}


@pytest.fixture(autouse=True)
def credential(monkeypatch):
    monkeypatch.setenv("MCP_CREDENTIAL", CREDENTIAL)


@pytest.fixture
def calendar_credential(monkeypatch):
    """The three-field OAuth JSON, plus a cleared module-level token cache.

    The bridge holds its access token in a process global; leaving one behind
    would let a later test skip the refresh it means to observe.
    """
    monkeypatch.setenv(
        "MCP_CREDENTIAL",
        json.dumps(
            {
                "client_id": "client-id",
                "client_secret": "client-secret",
                "refresh_token": REFRESH_TOKEN,
            }
        ),
    )
    monkeypatch.setattr(gcal_bridge, "_access_token", "")
    monkeypatch.setattr(gcal_bridge, "_access_token_expiry", 0.0)


def calendar_config(origin):
    import argparse

    return argparse.Namespace(api_base=origin, token_base=origin, calendar="primary")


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


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        # The two tags seen live on 2026-07-31: a page Exa cannot re-crawl, and
        # one whose live crawl times out. Both arrive as HTTP 200.
        (
            [{"status": "error", "error": {"httpStatusCode": 404, "tag": "CRAWL_NOT_FOUND"}}],
            "upstream_crawl_failed:CRAWL_NOT_FOUND",
        ),
        (
            [{"status": "error", "error": {"tag": "CRAWL_LIVECRAWL_TIMEOUT"}}],
            "upstream_crawl_failed:CRAWL_LIVECRAWL_TIMEOUT",
        ),
        # A tag is a provider string, so it is an error body like any other:
        # anything outside the fixed token class degrades rather than travels.
        ([{"error": {"tag": f"leaked {CREDENTIAL}"}}], "upstream_crawl_failed:unknown"),
        # No side channel at all is the one case that really is a bad shape.
        ([], "upstream_invalid_shape"),
    ],
)
def test_a_per_item_upstream_error_is_named_rather_than_called_a_bad_shape(statuses, expected):
    """Invariant 2, in the form a live task broke it. Exa reports a failed
    fetch as HTTP 200 with an empty ``results`` and the reason in ``statuses``.
    Reading only ``results`` turned every such reply into
    ``upstream_invalid_shape`` — a receipt that names neither what went wrong
    nor what to try instead, which cost task_64b8ac4a three strikes on
    2026-07-31."""
    payload = {"results": [], "statuses": statuses}

    with FakeProvider(lambda _: (200, payload)) as provider:
        with pytest.raises(BridgeError) as caught:
            exa_bridge.tool_get_contents(config(provider.origin), {"url": "https://example.test/a"})

    assert str(caught.value) == expected
    assert CREDENTIAL not in str(caught.value)


def test_a_fetch_prefers_a_live_crawl_but_reports_when_it_got_a_cached_one():
    """Invariant 1. Requiring a live crawl (``maxAgeHours: 0``) is what made a
    fetchable page unfetchable; the freshness concern it was added for is met
    by carrying the provider's own ``source`` into the observation, so a stale
    page is legible as stale instead of being refused."""
    payload = {
        "results": [{"text": "Body text.", "title": "A page", "url": "https://example.test/a"}],
        "statuses": [{"status": "success", "source": "cached"}],
    }

    with FakeProvider(lambda _: (200, payload)) as provider:
        _rendered, value = exa_bridge.tool_get_contents(
            config(provider.origin), {"url": "https://example.test/a"}
        )

        (request,) = provider.requests

    assert "maxAgeHours" not in request["body"], "a live crawl is preferred, never required"
    assert request["body"]["livecrawl"] == "preferred"
    (result,) = value["results"]
    assert result["source"] == "cached"


def test_the_firecrawl_bridge_normalizes_a_scrape_the_same_way():
    payload = {"data": {"markdown": "# A page\n\nBody text.", "metadata": {"title": "A page"}}}

    with FakeProvider(lambda _: (200, payload)) as provider:
        rendered, _value = firecrawl_bridge.tool_scrape(
            config(provider.origin), {"url": "https://example.test/a"}
        )

    assert "A page" in rendered
    assert CREDENTIAL not in rendered


# --------------------------------------------------------------------------
# Google Calendar
# --------------------------------------------------------------------------


CREATED_EVENT = {
    "id": EVENT_ID,
    "summary": "Pickleball with Sarah",
    "status": "confirmed",
    "start": {"dateTime": "2026-07-30T20:00:00-04:00"},
    "end": {"dateTime": "2026-07-30T21:00:00-04:00"},
}


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        (
            "tool_create_event",
            {
                "event_id": EVENT_ID,
                "summary": "Pickleball with Sarah",
                "start": "2026-07-30T20:00:00-04:00",
                "end": "2026-07-30T21:00:00-04:00",
            },
        ),
        ("tool_get_event", {"event_id": EVENT_ID}),
        (
            "tool_update_event",
            {"event_id": EVENT_ID, "summary": "Pickleball with Sarah"},
        ),
        ("tool_delete_event", {"event_id": EVENT_ID}),
    ],
)
def test_a_calendar_write_is_readable_as_fields_and_not_as_an_opaque_string(
    calendar_credential, tool, arguments
):
    """Invariant 1: one envelope, whatever the provider returned.

    Without `structuredContent` the gateway falls back to the text block, so
    `mcp_result` arrives as a serialized JSON *string*. `_field` walks dicts
    and lists only, so a string ends the walk and **no** `mcp_result.<field>`
    path can ever resolve — while `P3_SIDE_EFFECT_VERIFIABILITY` requires an
    observational criterion on exactly these steps. That made every calendar
    write an unsatisfiable step, which is what killed `task_5c3dc0b5`
    (2026-07-29) after its event had already been created. The search bridges
    got this on 2026-07-19; the calendar never did.
    """
    body = json.dumps(CREATED_EVENT).encode()
    with FakeCalendar(lambda: (200, body)) as provider:
        rendered, structured = getattr(gcal_bridge, tool)(
            calendar_config(provider.origin), arguments
        )

    assert structured is not None, "no structuredContent: mcp_result stays an opaque string"
    assert structured == json.loads(rendered), "the structure must mirror the text exactly"
    assert structured["event"]["event_id"] == EVENT_ID


def test_the_calendar_delete_request_is_built_as_the_provider_expects(calendar_credential):
    """One fixed path on the pinned calendar, and no attendee ever notified."""
    with FakeCalendar(lambda: (204, b"")) as provider:
        gcal_bridge.tool_delete_event(calendar_config(provider.origin), {"event_id": EVENT_ID})

        token_request, delete_request = provider.requests

    assert token_request["path"] == "/token"
    assert delete_request["method"] == "DELETE"
    assert delete_request["path"].startswith(f"/calendar/v3/calendars/primary/events/{EVENT_ID}?")
    assert "sendUpdates=none" in delete_request["path"]
    assert delete_request["headers"]["authorization"] == f"Bearer {ACCESS_TOKEN}"
    assert REFRESH_TOKEN not in json.dumps(delete_request)


def test_a_deletion_that_returns_no_body_is_a_receipt_and_not_a_parse_error(calendar_credential):
    """Google answers a successful delete with 204 and nothing else.

    Reading that as JSON yields `upstream_invalid_json` — a failed receipt for
    an effect that happened, which is the one error shape a destructive tool
    must never produce, because the safe response to an unclear failure is to
    try again.
    """
    with FakeCalendar(lambda: (204, b"")) as provider:
        rendered, _structured = gcal_bridge.tool_delete_event(
            calendar_config(provider.origin), {"event_id": EVENT_ID}
        )

    assert json.loads(rendered) == {"event": {"event_id": EVENT_ID, "status": "cancelled"}}


def test_an_already_cancelled_event_is_idempotent_but_an_unknown_id_is_not(calendar_credential):
    """Both are "upstream has no such event"; only one means the caller won.

    410 says it existed and is gone, so a retry resolves to the same success.
    404 says the `event_id` was wrong — reporting that as a deletion would
    tell the operator something was removed when nothing was.
    """
    with FakeCalendar(lambda: (410, b"")) as provider:
        rendered, _structured = gcal_bridge.tool_delete_event(
            calendar_config(provider.origin), {"event_id": EVENT_ID}
        )

    assert json.loads(rendered)["idempotent_replay"] is True

    with FakeCalendar(lambda: (404, b"")) as provider:
        with pytest.raises(BridgeError, match="event_not_found"):
            gcal_bridge.tool_delete_event(calendar_config(provider.origin), {"event_id": EVENT_ID})


def _calendar_pages(*pages):
    """Serve a fixed sequence of Calendar list pages, then repeat the last.

    The OAuth refresh shares the responder, so its own reply must not consume
    a page — `FakeCalendar` answers `/token` before calling us.
    """
    remaining = list(pages)

    def respond():
        page = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        return 200, json.dumps(page).encode()

    return respond


def _page(count, *, day, token=None):
    """One page of `count` events on a fixed day, with distinct ids."""
    page = {
        "items": [
            {
                "id": f"evt{day:02d}{index:04d}",
                "summary": "Work",
                "status": "confirmed",
                "start": {"dateTime": f"2026-08-{day:02d}T09:00:00-04:00"},
                "end": {"dateTime": f"2026-08-{day:02d}T16:00:00-04:00"},
            }
            for index in range(count)
        ]
    }
    if token is not None:
        page["nextPageToken"] = token
    return page


@pytest.mark.parametrize(
    "pages, expected_events, expected_truncated",
    [
        # The window fits: two pages, the second closing the stream.
        ([_page(3, day=3, token="page2"), _page(2, day=4)], 5, False),
        # Full pages that keep offering more: the bridge stops at its own
        # bound and says so rather than presenting a prefix as the whole.
        ([_page(gcal_bridge.MAX_EVENTS, day=3, token="more")], gcal_bridge.MAX_EVENTS, True),
    ],
    ids=["window_covered", "internal_bound"],
)
def test_a_calendar_list_covers_its_window_or_says_it_could_not(
    calendar_credential, pages, expected_events, expected_truncated
):
    """Invariant 1, in the form the single-page read broke.

    Google answers with one page and a `nextPageToken`; a bridge that ignores
    the token returns the window's first page and calls it the window. The
    flag matters as much as the events: `truncated: false` is an affirmative
    claim of completeness, and the model reported "no events" on Friday
    because it believed one (`task_e1b96871`, 2026-07-31).
    """
    with FakeCalendar(_calendar_pages(*pages)) as provider:
        _rendered, structured = gcal_bridge.tool_list_events(
            calendar_config(provider.origin),
            {"time_min": "2026-08-03T00:00:00-04:00", "time_max": "2026-08-09T00:00:00-04:00"},
        )

        listings = [r for r in provider.requests if "/events" in r["path"]]

    assert len(structured["results"]) == expected_events
    assert structured["truncated"] is expected_truncated
    assert len(listings) > 1, "the bridge asked for one page and stopped"
    assert "pageToken=page2" in listings[1]["path"] or "pageToken=more" in listings[1]["path"]


def test_a_listed_event_carries_no_free_text_so_one_link_cannot_cost_it(calendar_credential):
    """A detector hit inside a results[] item drops that whole item
    (`drop_redacted_results`), so every field the bridge emits is a field that
    can cost the caller an entire event. A Zoom URL with a `pwd=` query reads
    as `high_entropy`, and four of Peter's real events vanished that way in
    `task_e1b96871`. A schedule listing needs no prose; `get_event` still
    carries it for the one event a caller asks about by id.
    """
    page = _page(1, day=3)
    page["items"][0]["description"] = "Join: https://us02web.zoom.us/j/89123456789?pwd=aZ9kQ2xLbT1"
    page["items"][0]["location"] = "Conference room"

    with FakeCalendar(_calendar_pages(page)) as provider:
        _rendered, structured = gcal_bridge.tool_list_events(
            calendar_config(provider.origin),
            {"time_min": "2026-08-03T00:00:00-04:00", "time_max": "2026-08-09T00:00:00-04:00"},
        )

    (listed,) = structured["results"]
    assert set(listed) == {"end", "event_id", "start", "status", "summary"}

    with FakeCalendar(lambda: (200, json.dumps(CREATED_EVENT).encode())) as provider:
        _rendered, detailed = gcal_bridge.tool_get_event(
            calendar_config(provider.origin), {"event_id": EVENT_ID}
        )

    assert "location" in detailed["event"], "get_event is the detail read; it keeps the prose"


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


# --------------------------------------------------------------------------
# The configured search worker
# --------------------------------------------------------------------------


def test_the_search_worker_request_carries_the_query_and_a_bearer_header():
    """The credential goes in a header, never the query string — a URL is the
    one part of a request that reliably ends up in somebody's logs."""
    with FakeProvider(lambda body: (200, {"results": []})) as provider:
        search_bridge.tool_search(config(provider.origin), {"query": "weather falls church"})

        (request,) = provider.requests

    assert request["path"].startswith("/search?")
    assert "q=weather+falls+church" in request["path"]
    assert request["headers"]["authorization"] == f"Bearer {CREDENTIAL}"
    assert CREDENTIAL not in request["path"]
    # Cloudflare 403s urllib's default agent whatever the token says, so the
    # bridge must identify itself (verified live during the attach ceremony).
    assert request["headers"]["user-agent"] == search_bridge.USER_AGENT


def test_the_search_worker_response_normalizes_to_the_harness_observation_shape():
    upstream = {
        "results": [
            {
                "title": "Falls Church, VA Weather",
                "url": "https://www.accuweather.com/en/us/falls-church/22046/weather-forecast",
                "snippet": "Tonight: A heavy thunderstorm this evening",
                "rank": 1,  # an unknown field is ignored, not fatal
            }
        ]
    }
    with FakeProvider(lambda body: (200, upstream)) as provider:
        rendered, structured = search_bridge.tool_search(
            config(provider.origin), {"query": "weather"}
        )

    assert structured == json.loads(rendered), "structuredContent must mirror the text"
    (row,) = structured["results"]
    assert set(row) == {"snippet", "title", "url"}
    assert row["url"] == upstream["results"][0]["url"]


def test_the_search_worker_caps_the_result_count_it_was_asked_for():
    upstream = {
        "results": [
            {"title": f"t{i}", "url": f"https://e.test/{i}", "snippet": "s"} for i in range(10)
        ]
    }
    with FakeProvider(lambda body: (200, upstream)) as provider:
        _rendered, structured = search_bridge.tool_search(
            config(provider.origin), {"query": "weather", "num_results": 3}
        )

    assert len(structured["results"]) == 3

    with FakeProvider(lambda body: (200, upstream)) as provider:
        with pytest.raises(BridgeError, match="invalid_argument:num_results"):
            search_bridge.tool_search(
                config(provider.origin), {"query": "weather", "num_results": 99}
            )
