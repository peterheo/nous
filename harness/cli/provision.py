"""Operator surface for provisioning the mobile companion (MOBILE §6.3).

Displays the pairing payload once, for one-time manual transfer to the
device. Nothing here writes: the companion token exists in the server's
environment variable and, after pairing, the device enclave — and nowhere
else. There is no persistence to delete afterwards because none is created.

Deviation from §6.3, recorded in `DECISIONS.md` 2026-08-07: the payload is
printed rather than rendered as a QR code. Rendering one needs an encoder the
harness allowlist has no package for, and *scanning* one needs a camera
package the mobile spec's own §2 app allowlist does not contain — so QR would
be two dependency amendments to save one paste.
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys

from harness.config import Settings, load

# 32 bytes of entropy, URL-safe so it survives a paste through anything.
TOKEN_BYTES = 32


def payload(settings: Settings, origin: str) -> str:
    """The single line the device is given. One origin, one token, nothing else."""
    return json.dumps(
        {"origin": origin, "companion_token": settings.server.companion_token},
        separators=(",", ":"),
        sort_keys=True,
    )


def default_origin(settings: Settings) -> str:
    """The tailnet HTTPS name, which is what `tailscale serve` publishes.

    Deliberately not `host:port`: the device must never be taught to reach
    the harness by a route that bypasses the proxy.
    """
    return f"https://{settings.server.host}"


def check_ready(settings: Settings) -> str | None:
    """Why this deploy cannot pair a device yet, or None if it can."""
    server = settings.server
    if not server.companion_token_env:
        return (
            "no companion credential is configured: set "
            "[server].companion_token_env in config.toml, and "
            "[server].require_bearer = 'always' alongside it"
        )
    if server.require_bearer != "always":
        return (
            f"[server].require_bearer is {server.require_bearer!r}; a companion "
            "credential requires 'always' (the process refuses to start otherwise)"
        )
    if not server.companion_token:
        return (
            f"{server.companion_token_env} is not exported in this shell. Run this "
            "where the harness environment is set — the token is never stored in "
            "config.toml or read back from the server."
        )
    return None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Show the one-time pairing payload for the mobile companion."
    )
    parser.add_argument("--config", default="config.toml", help="path to config.toml")
    commands = parser.add_subparsers(dest="command", required=True)

    show = commands.add_parser("show", help="print the pairing payload for this deploy")
    show.add_argument(
        "--origin",
        help="origin the device dials (default: the tailnet HTTPS name from config)",
    )
    commands.add_parser("mint", help="print a fresh companion token to export; stores nothing")

    args = parser.parse_args()

    if args.command == "mint":
        print(secrets.token_urlsafe(TOKEN_BYTES))
        print(
            "\nExport this as the variable named by [server].companion_token_env, "
            "restart the harness, then run `show`.\n"
            "Rotating it and restarting is also how a lost device is revoked.",
            file=sys.stderr,
        )
        return

    settings = load(args.config)
    problem = check_ready(settings)
    if problem is not None:
        print(f"cannot provision: {problem}", file=sys.stderr)
        raise SystemExit(1)

    origin = args.origin or default_origin(settings)
    print(f"origin:  {origin}")
    print(f"payload: {payload(settings, origin)}")
    print(
        "\nEnter this in the app's pairing screen once. It is not written anywhere;\n"
        "run this command again if you need it.",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
