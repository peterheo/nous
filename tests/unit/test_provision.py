"""The mobile build environment (MOBILE §4, §6.3).

One thing matters here: the build env names the proxy origin and the companion
credential, and a deploy that cannot safely build one says so instead of
printing something that half-works. MB6 changed the rendering — exports for a
build shell rather than a pairing payload — not the invariant.
"""

from __future__ import annotations

import pytest

from harness.cli import provision
from harness.config import ServerSettings, Settings

CONFIGURED = ServerSettings(
    host="peter-sys.tail0000.ts.net",
    require_bearer="always",
    bearer_token="operator-token",
    companion_token_env="HARNESS_COMPANION_TOKEN",
    companion_token="companion-token",
)


def settings_with(**overrides) -> Settings:
    return Settings(server=CONFIGURED.model_copy(update=overrides))


def test_the_build_env_names_the_proxy_origin_and_the_companion_token():
    settings = settings_with()

    origin = provision.default_origin(settings)
    env = provision.build_env(settings, origin)

    # https, and no port: the app must not be taught a route that reaches
    # the harness around `tailscale serve`.
    assert origin == "https://peter-sys.tail0000.ts.net"
    assert env == {"NOUS_ORIGIN": origin, "NOUS_COMPANION_TOKEN": "companion-token"}
    assert provision.check_ready(settings) is None
    # The operator token is the one credential that never leaves the machine.
    assert "operator-token" not in provision.exports(settings, origin)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        # Nothing configured: the build would carry a token that authenticates
        # nothing, on a deploy that would refuse to start with one.
        ({"companion_token_env": "", "companion_token": ""}, "no companion credential"),
        # Configured without always-bearer — the combination the harness
        # refuses to start with, caught here before the operator restarts into it.
        ({"require_bearer": "auto"}, "require_bearer"),
        # Configured but unexported: the shell running this is not the shell
        # running the harness, and an empty token would build an app that 401s.
        ({"companion_token": ""}, "not exported"),
    ],
)
def test_a_deploy_that_cannot_build_an_app_says_why(overrides, expected):
    problem = provision.check_ready(settings_with(**overrides))

    assert problem is not None
    assert expected in problem
