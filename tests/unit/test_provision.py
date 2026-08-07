"""The mobile pairing payload (MOBILE §6.3).

One thing matters here: the payload names the proxy origin and the companion
credential, and a deploy that cannot safely pair says so instead of printing
something that half-works.
"""

from __future__ import annotations

import json

import pytest

from harness.cli import provision
from harness.config import ServerSettings, Settings

PAIRED = ServerSettings(
    host="peter-sys.tail0000.ts.net",
    require_bearer="always",
    bearer_token="operator-token",
    companion_token_env="HARNESS_COMPANION_TOKEN",
    companion_token="companion-token",
)


def settings_with(**overrides) -> Settings:
    return Settings(server=PAIRED.model_copy(update=overrides))


def test_the_payload_names_the_proxy_origin_and_the_companion_token():
    settings = settings_with()

    origin = provision.default_origin(settings)
    payload = json.loads(provision.payload(settings, origin))

    # https, and no port: the device must not be taught a route that reaches
    # the harness around `tailscale serve`.
    assert origin == "https://peter-sys.tail0000.ts.net"
    assert payload == {"origin": origin, "companion_token": "companion-token"}
    assert provision.check_ready(settings) is None
    # The operator token is the one credential that never leaves the machine.
    assert "operator-token" not in json.dumps(payload)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        # Nothing configured: pairing would produce a token that authenticates
        # nothing, on a deploy that would refuse to start with one.
        ({"companion_token_env": "", "companion_token": ""}, "no companion credential"),
        # Configured without always-bearer — the combination the harness
        # refuses to start with, caught here before the operator restarts into it.
        ({"require_bearer": "auto"}, "require_bearer"),
        # Configured but unexported: the shell running this is not the shell
        # running the harness, and printing an empty token would pair nothing.
        ({"companion_token": ""}, "not exported"),
    ],
)
def test_a_deploy_that_cannot_pair_says_why(overrides, expected):
    problem = provision.check_ready(settings_with(**overrides))

    assert problem is not None
    assert expected in problem
