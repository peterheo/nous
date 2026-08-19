"""The Google OAuth refresh-token flow shared by the Google provider bridges.

`gcal_bridge` and `gmail_bridge` authenticate identically: the operator
supplies a three-field credential through `MCP_CREDENTIAL`, the bridge trades
the refresh token for an access token against the provider's token endpoint,
and every credential it holds — including the access token it just minted —
is scrubbed from anything on its way back to the harness gateway.

That flow lived in both bridges as a byte-identical block until 2026-08-19.
It is credential-handling code under the "no secret ever logged or stored"
invariant, so two copies meant a redaction fix could land in one bridge and
silently leave the other exposed; it lives here once now.

The token cache is instance state rather than a module global because the two
bridges hold *separate* refresh tokens under separate scopes. Each bridge owns
one `GoogleOAuth`, so a calendar token can never be presented to Gmail — in
production they are separate processes anyway, but the tests import both into
one interpreter, where a shared singleton would cross the streams.

Like the bridges themselves this module is stdlib-only and never imports the
``harness`` package.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from urllib.parse import urlencode
from urllib.request import Request

from http_bridge import BridgeError, UpstreamHTTPError, read_json, redact

__all__ = ["CREDENTIAL_FIELDS", "GoogleOAuth"]

CREDENTIAL_FIELDS = ("client_id", "client_secret", "refresh_token")

# One credential field is a bearer secret, so a hostile or corrupt environment
# value is refused rather than forwarded upstream.
_MAX_FIELD_BYTES = 16_384

# Refresh a minute early so a token cannot expire mid-flight between the
# check and the upstream call it authorizes.
_EXPIRY_MARGIN_S = 60.0


class GoogleOAuth:
    """One bridge's Google credential, access-token cache, and redaction set."""

    def __init__(self) -> None:
        self.access_token = ""
        self.access_token_expiry = 0.0

    def credential(self) -> dict[str, str]:
        """Parse and validate the operator's `MCP_CREDENTIAL`.

        The field set must match exactly: an unexpected key means the operator
        provisioned something other than the three-field refresh credential
        this flow understands, and guessing at it risks sending material to an
        endpoint it was not issued for.
        """
        raw = os.environ.get("MCP_CREDENTIAL", "")
        if not raw:
            raise BridgeError("credential_required")
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            raise BridgeError("invalid_credential") from None
        if not isinstance(value, dict) or set(value) != set(CREDENTIAL_FIELDS):
            raise BridgeError("invalid_credential")
        result: dict[str, str] = {}
        for name in CREDENTIAL_FIELDS:
            item = value.get(name)
            if not isinstance(item, str) or not item or len(item) > _MAX_FIELD_BYTES:
                raise BridgeError("invalid_credential")
            result[name] = item
        return result

    def secret_values(self) -> tuple[str, ...]:
        """Every secret this bridge currently holds, longest first.

        Longest-first matters: a short secret that is a substring of a longer
        one would otherwise redact part of it and leave the remainder legible.
        Read straight from the environment rather than from `credential` so a
        malformed credential still contributes whatever strings it does carry.
        """
        values: list[str] = []
        raw = os.environ.get("MCP_CREDENTIAL", "")
        try:
            credential = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            credential = None
        if isinstance(credential, dict):
            values.extend(
                item
                for name in CREDENTIAL_FIELDS
                if isinstance((item := credential.get(name)), str) and item
            )
        if self.access_token:
            values.append(self.access_token)
        return tuple(sorted(set(values), key=len, reverse=True))

    def redact(self, value: object) -> object:
        """Scrub every credential this bridge holds, including the live token.

        Unlike the single-key bridges the secret set is dynamic — it grows an
        access token once one has been fetched — so it is recomputed per call
        rather than bound at startup.
        """
        return redact(value, self.secret_values())

    def redact_text(self, text: str) -> str:
        clean = self.redact(text)
        assert isinstance(clean, str)
        return clean

    def refresh(self, config: argparse.Namespace) -> str:
        """Trade the refresh token for a fresh access token and cache it."""
        credential = self.credential()
        body = urlencode(
            {
                "client_id": credential["client_id"],
                "client_secret": credential["client_secret"],
                "grant_type": "refresh_token",
                "refresh_token": credential["refresh_token"],
            }
        ).encode("ascii")
        request = Request(
            f"{config.token_base}/token",
            data=body,
            headers={
                "accept": "application/json",
                "content-type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            response = read_json(request)
        except UpstreamHTTPError as error:
            raise BridgeError(f"token_http_error:{error.status}") from None
        token = response.get("access_token")
        expires_in = response.get("expires_in", 3600)
        if (
            not isinstance(token, str)
            or not token
            or isinstance(expires_in, bool)
            or not isinstance(expires_in, int | float)
            or expires_in <= 0
        ):
            raise BridgeError("token_invalid_response")
        self.access_token = token
        self.access_token_expiry = time.monotonic() + float(expires_in)
        return token

    def token(self, config: argparse.Namespace, *, force: bool = False) -> str:
        """The cached access token, refreshed when stale or when `force`.

        `force` is how a caller retries a single 401: the provider rejected a
        token this bridge still believed was valid.
        """
        if (
            not force
            and self.access_token
            and time.monotonic() < self.access_token_expiry - _EXPIRY_MARGIN_S
        ):
            return self.access_token
        return self.refresh(config)
