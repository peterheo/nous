#!/usr/bin/env python3
"""Mint the `gmail.readonly` refresh token the Gmail bridge needs.

Reuses the client the calendar credential already carries — same Google OAuth
client, separate consent — and writes a *separate* refresh token scoped to mail
alone. Google binds granted scopes to the refresh token, so re-consenting the
calendar's token to cover both scopes would give each bridge the other's
authority; two tokens keep each holding only what it needs.

Run it on peter-sys:

    python3 deploy/mint-gmail-token.py

It writes the consent URL to a root-only file, waits for Google to redirect
back to a loopback port, exchanges the code, refuses anything that did not come
back as exactly `gmail.readonly`, and writes `/root/nous-secrets/gmail-oauth`
with mode 0600 — the shape and permissions `FileCredentials` requires.

Two things to get right before running:

1. **The redirect URI must be registered.** The calendar credential was issued
   under a *Web* OAuth client, and Google matches redirect URIs exactly. Add
   `http://localhost:8765/` to that client's Authorized redirect URIs in the
   Google Cloud console, or pass `--port` to match one already registered.

2. **The browser must reach this port.** Consent happens wherever your browser
   is; the listener is on peter-sys. From the MacBook, forward the port first:

       ssh -L 8765:localhost:8765 peter-sys

Nothing secret is printed: the consent URL carries the client id, so it goes to
a 0600 file rather than the terminal, and that file is removed once the token
is written.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import secrets
import sys
import urllib.parse
import urllib.request
from pathlib import Path

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
# Long enough to register the redirect URI in the Google console mid-run, which
# is the step most likely to be discovered only once consent is attempted.
CONSENT_TIMEOUT_S = 900

PAGE = b"""<!doctype html><meta charset="utf-8">
<title>Nous</title><p>Consent received. You can close this tab.</p>"""


def _write_private(path: Path, text: str) -> None:
    """Create at 0600 rather than chmod after, so there is no readable window."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(text)


def _client(source: Path) -> tuple[str, str]:
    try:
        value = json.loads(source.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise SystemExit(f"cannot read the existing credential at {source}: {error}") from None
    client_id = value.get("client_id")
    client_secret = value.get("client_secret")
    if not isinstance(client_id, str) or not isinstance(client_secret, str):
        raise SystemExit(f"{source} carries no client_id/client_secret pair")
    return client_id, client_secret


def _consent_url(client_id: str, redirect_uri: str, state: str) -> str:
    query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": SCOPE,
            # `offline` is what makes Google return a refresh token at all, and
            # `consent` forces a fresh grant rather than reusing the calendar's.
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "false",
            "state": state,
        }
    )
    return f"{AUTH_ENDPOINT}?{query}"


def _await_code(port: int, state: str) -> str:
    """Serve exactly one redirect and return its authorization code."""
    received: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's interface
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            received["code"] = (query.get("code") or [""])[0]
            received["state"] = (query.get("state") or [""])[0]
            received["error"] = (query.get("error") or [""])[0]
            self.send_response(200)
            self.send_header("content-type", "text/html; charset=utf-8")
            self.send_header("content-length", str(len(PAGE)))
            self.end_headers()
            self.wfile.write(PAGE)

        def log_message(self, *_args: object) -> None:
            return

    with http.server.HTTPServer(("127.0.0.1", port), Handler) as server:
        server.timeout = CONSENT_TIMEOUT_S
        server.handle_request()

    if not received:
        raise SystemExit(f"no redirect arrived within {CONSENT_TIMEOUT_S}s")
    if received.get("error"):
        raise SystemExit(f"Google refused the consent: {received['error']}")
    # Rejecting a mismatched state is what stops a redirect this run did not
    # initiate from minting a token into the credential file.
    if not secrets.compare_digest(received.get("state", ""), state):
        raise SystemExit("state mismatch: the redirect did not belong to this run")
    code = received.get("code", "")
    if not code:
        raise SystemExit("the redirect carried no authorization code")
    return code


def _exchange(client_id: str, client_secret: str, code: str, redirect_uri: str) -> str:
    body = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
    ).encode("ascii")
    request = urllib.request.Request(
        TOKEN_ENDPOINT,
        data=body,
        headers={"content-type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read(1_000_000))
    except urllib.error.HTTPError as error:
        # Google's error bodies name the cause (invalid_grant,
        # redirect_uri_mismatch) and carry no credential of ours.
        raise SystemExit(
            f"token exchange failed: HTTP {error.code} {error.read(4_096)!r}"
        ) from None
    except OSError as error:
        raise SystemExit(f"token exchange failed: {error}") from None

    granted = set(str(payload.get("scope", "")).split())
    if granted != {SCOPE}:
        # Anything wider is the failure this script exists to prevent: a mail
        # token that also carries calendar authority, or vice versa.
        raise SystemExit(f"refusing to write: granted scopes were {sorted(granted)}, not [{SCOPE}]")
    refresh_token = payload.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise SystemExit("no refresh_token in the response (was access_type=offline honored?)")
    return refresh_token


def _write_credential(destination: Path, client_id: str, client_secret: str, token: str) -> None:
    _write_private(
        destination,
        json.dumps(
            {"client_id": client_id, "client_secret": client_secret, "refresh_token": token}
        ),
    )
    print(f"ok: wrote {destination} (0600), scope {SCOPE}")


def _pending_state(url_path: Path) -> str:
    """The `state` of the consent URL this run is completing.

    Consent can happen on a device that cannot reach the loopback listener — a
    phone, say — where the redirect fails to load but the browser's address bar
    still holds the code. Completing from that pasted URL keeps the same state
    check the listener does; it is read back from the consent URL rather than
    trusted from the paste.
    """
    try:
        query = urllib.parse.urlsplit(url_path.read_text().strip()).query
    except OSError as error:
        raise SystemExit(f"no consent URL at {url_path} to complete: {error}") from None
    state = (urllib.parse.parse_qs(query).get("state") or [""])[0]
    if not state:
        raise SystemExit(f"{url_path} carries no state to match")
    return state


def _code_from_redirect(redirect_url: str, expected_state: str) -> str:
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(redirect_url).query)
    error = (query.get("error") or [""])[0]
    if error:
        raise SystemExit(f"Google refused the consent: {error}")
    if not secrets.compare_digest((query.get("state") or [""])[0], expected_state):
        raise SystemExit("state mismatch: that redirect did not belong to the pending consent")
    code = (query.get("code") or [""])[0]
    if not code:
        raise SystemExit("that URL carries no authorization code")
    return code


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--secrets-dir", default="/root/nous-secrets", type=Path)
    parser.add_argument("--source", default="gcal-oauth", help="credential to reuse the client of")
    parser.add_argument("--out", default="gmail-oauth")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--redirect-url",
        help="complete a pending consent from the URL the browser was redirected to, "
        "for a browser that cannot reach this host's loopback port",
    )
    args = parser.parse_args()

    client_id, client_secret = _client(args.secrets_dir / args.source)
    redirect_uri = f"http://localhost:{args.port}/"
    url_path = args.secrets_dir / "gmail-auth-url.txt"

    if args.redirect_url:
        code = _code_from_redirect(args.redirect_url, _pending_state(url_path))
        refresh_token = _exchange(client_id, client_secret, code, redirect_uri)
        url_path.unlink(missing_ok=True)
        _write_credential(args.secrets_dir / args.out, client_id, client_secret, refresh_token)
        return

    state = secrets.token_urlsafe(32)
    _write_private(url_path, _consent_url(client_id, redirect_uri, state) + "\n")
    print(f"1. open the URL in {url_path} (it carries the client id, so it is not printed)")
    print(f"2. consent as the mailbox owner; Google will redirect to {redirect_uri}")
    print(f"waiting up to {CONSENT_TIMEOUT_S}s ...", flush=True)

    try:
        code = _await_code(args.port, state)
        refresh_token = _exchange(client_id, client_secret, code, redirect_uri)
    finally:
        url_path.unlink(missing_ok=True)

    _write_credential(args.secrets_dir / args.out, client_id, client_secret, refresh_token)


if __name__ == "__main__":
    sys.exit(main())
