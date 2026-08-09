"""Operator surface for building the mobile companion (MOBILE §4, §6.3).

Prints the two environment exports the app build reads. Nothing here writes:
the companion token exists in the server's environment variable and, after a
build, in that build's binary — and nowhere else. There is no persistence to
delete afterwards because none is created.

MB6 removed provisioning. This used to print a pairing payload to type into
the app; the app has no pairing screen now, and the credential is compiled in
from `NOUS_ORIGIN` and `NOUS_COMPANION_TOKEN`. `mint` is unchanged and is
still how a rotation starts — the difference is that the rotation now ends in
a rebuild rather than a re-pair.
"""

from __future__ import annotations

import argparse
import secrets
import shlex
import sys

from harness.config import Settings, load

# 32 bytes of entropy, URL-safe so it survives a paste through anything.
TOKEN_BYTES = 32


def build_env(settings: Settings, origin: str) -> dict[str, str]:
    """What the app build reads (MOBILE §4). One origin, one token, nothing else."""
    return {
        "NOUS_ORIGIN": origin,
        "NOUS_COMPANION_TOKEN": settings.server.companion_token,
    }


def exports(settings: Settings, origin: str) -> str:
    """The same, as lines to paste into the build shell."""
    return "\n".join(
        f"export {name}={shlex.quote(value)}" for name, value in build_env(settings, origin).items()
    )


def default_origin(settings: Settings) -> str:
    """The tailnet HTTPS name, which is what `tailscale serve` publishes.

    Deliberately not `host:port`: the device must never be taught to reach
    the harness by a route that bypasses the proxy.
    """
    return f"https://{settings.server.host}"


def check_ready(settings: Settings) -> str | None:
    """Why this deploy cannot build a companion app yet, or None if it can."""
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
        description="Show the build environment for the mobile companion app."
    )
    parser.add_argument("--config", default="config.toml", help="path to config.toml")
    commands = parser.add_subparsers(dest="command", required=True)

    show = commands.add_parser("show", help="print the build exports for this deploy")
    show.add_argument(
        "--origin",
        help="origin the app dials (default: the tailnet HTTPS name from config)",
    )
    commands.add_parser("mint", help="print a fresh companion token to export; stores nothing")

    args = parser.parse_args()

    if args.command == "mint":
        print(secrets.token_urlsafe(TOKEN_BYTES))
        print(
            "\nExport this as the variable named by [server].companion_token_env, "
            "restart the harness, then run `show`.\n"
            "Rotating it and restarting is also how a lost device is revoked — "
            "but the app carries the old token in its binary, so revocation is "
            "only complete once the phone is rebuilt (MOBILE §6.3).",
            file=sys.stderr,
        )
        return

    settings = load(args.config)
    problem = check_ready(settings)
    if problem is not None:
        print(f"cannot provision: {problem}", file=sys.stderr)
        raise SystemExit(1)

    origin = args.origin or default_origin(settings)
    print(exports(settings, origin))
    print(
        "\nPaste these into the shell that runs `npx expo run:ios` in nous-mobile.\n"
        "They are not written anywhere; run this command again if you need them.\n"
        "The token ends up in the app binary, so build locally and never through EAS.",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
