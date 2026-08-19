"""Shared HTTP plumbing for the stdlib-only stdio MCP bridges.

Every bridge talks to exactly one operator-pinned origin over HTTP, refuses
redirects, reads a bounded body, and must never let a credential reach stdout.
Those are the same rules for each provider, so they live here once; what
differs between providers — authentication, request schemas, response
normalization, and URL policy — stays in the provider adapter.

Like the bridges themselves this module is stdlib-only and never imports the
``harness`` package: the bridges run as separate processes with no application
code on their path.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

__all__ = [
    "UPSTREAM_LIMIT_BYTES",
    "BridgeError",
    "UpstreamHTTPError",
    "base_origin",
    "clean_string",
    "encoded",
    "public_url",
    "read_json",
    "read_no_content",
    "redact",
    "required_string",
]

UPSTREAM_LIMIT_BYTES = 5_000_000


class BridgeError(RuntimeError):
    """A stable, credential-free error safe to return over MCP."""


class UpstreamHTTPError(BridgeError):
    """An upstream status the adapter may want to react to (401 refresh, …).

    Its message is the same ``upstream_http_error:<status>`` string the
    bridges have always returned, so callers that only render the text are
    unaffected by the added type.
    """

    def __init__(self, status: int) -> None:
        super().__init__(f"upstream_http_error:{status}")
        self.status = status


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def encoded(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def base_origin(value: str, *, message: str) -> str:
    """Accept one bare HTTP(S) origin: no credentials, path, query, or fragment.

    Plain HTTP is allowed only for loopback, which is what the offline bridge
    tests bind. Anything else must be HTTPS.
    """
    parsed = urlsplit(value)
    local_http = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1"}
    if (
        parsed.scheme not in {"http", "https"}
        or (parsed.scheme == "http" and not local_http)
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise argparse.ArgumentTypeError(message)
    return value.rstrip("/")


def redact(value: object, secrets: tuple[str, ...]) -> object:
    """Replace every known secret value anywhere in a JSON-shaped structure."""
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[REDACTED]")
        return value
    if isinstance(value, list):
        return [redact(item, secrets) for item in value]
    if isinstance(value, dict):
        return {str(key): redact(item, secrets) for key, item in value.items()}
    return value


def clean_string(value: object, *, maximum: int) -> str:
    return value[:maximum] if isinstance(value, str) else ""


def required_string(arguments: dict[str, Any], name: str, maximum: int) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise BridgeError(f"invalid_argument:{name}")
    return value


def public_url(arguments: dict[str, Any], name: str = "url") -> str:
    """Accept one caller-supplied URL that names a public internet host.

    This is the bridges' half of the deny-by-default egress rule: a fetch tool
    takes its target from model output, so without this a crafted URL turns a
    bridge into a proxy for the loopback interface and the private ranges
    around it. Literal addresses are checked with `is_global`, which rejects
    loopback, link-local, private, and reserved ranges together; a name that is
    not a literal is left to resolve, since the harness pins DNS on its own
    side. `localhost` is refused by name because it is the one hostname
    guaranteed to resolve inward.
    """
    value = required_string(arguments, name, 4096)
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise BridgeError(f"invalid_argument:{name}")
    hostname = str(parsed.hostname).casefold()
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise BridgeError("private_target_denied")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise BridgeError("private_target_denied")
    return value


def _perform(request: Request, limit: int) -> bytes:
    """Perform one request and return its bounded body.

    Redirects are refused rather than followed, the body is read one byte past
    the limit so an oversized response is detected instead of truncated, and
    every failure becomes a fixed reason string — an upstream error body never
    passes through, because it is the most likely place for a credential to be
    echoed back.
    """
    try:
        with build_opener(_NoRedirects).open(request, timeout=30) as response:
            body = response.read(limit + 1)
    except HTTPError as error:
        raise UpstreamHTTPError(error.code) from None
    except (URLError, OSError):
        raise BridgeError("upstream_transport_error") from None
    if len(body) > limit:
        raise BridgeError("upstream_response_too_large")
    return body


def read_no_content(request: Request, *, limit: int = UPSTREAM_LIMIT_BYTES) -> None:
    """Perform one request whose success carries no body, and discard it.

    `read_json` cannot serve a 204: an empty body is not JSON, so a mutation
    that actually succeeded upstream would come back as `upstream_invalid_json`
    — a failed receipt for a completed effect. That is the worst shape of
    error for a destructive call, because the caller's only safe response to
    an unclear failure is to try again.
    """
    _perform(request, limit)


def read_json(request: Request, *, limit: int = UPSTREAM_LIMIT_BYTES) -> dict[str, Any]:
    """Perform one request and return its JSON object."""
    body = _perform(request, limit)
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise BridgeError("upstream_invalid_json") from None
    if not isinstance(value, dict):
        raise BridgeError("upstream_invalid_shape")
    return value
