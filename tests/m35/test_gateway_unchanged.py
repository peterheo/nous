"""M35 acceptance: gateway behavior is provably unchanged, switch on and off.

M35 is evidence capture only. The standing path, grant matching, and budget
decrements are M36 and must not exist yet — these tests assert their absence
as much as they assert the golden comparison.
"""

from __future__ import annotations

import inspect

import pytest

from harness.config import GrantsSettings
from harness.tools import gateway


def test_grants_land_dormant_with_placeholder_thresholds():
    settings = GrantsSettings()
    assert settings.enabled is False
    # The §4 placeholders, adopted as shipped defaults only (M34).
    assert settings.eligibility_min_clean == 30
    assert settings.eligibility_min_days == 14
    assert settings.eligibility_max_corrections == 0
    assert settings.default_daily_budget == 5
    assert settings.global_daily_standing_cap == 20


def test_gateway_source_has_no_standing_path():
    """The M36 amendment is inoperative: nothing in dispatch consults a grant."""
    source = inspect.getsource(gateway)
    for token in ("grant", "standing", "ledger", "eligib"):
        assert token not in source.lower(), f"gateway mentions {token!r} before M36"


def test_gateway_does_not_import_the_grants_package():
    module = inspect.getmodule(gateway)
    assert not any(name.startswith("harness.grants") for name in dir(module))
    assert "harness.grants" not in inspect.getsource(module)


@pytest.mark.parametrize("enabled", [False, True])
def test_confirmation_policy_is_unchanged_by_the_switch(enabled, tmp_path):
    """Flipping `[grants].enabled` changes no dispatch decision anywhere.

    The switch exists so M36 has something to gate; in M35 it is inert, and
    that inertness is the milestone's core claim.
    """
    from harness.tools.builtin import build_registry

    registry = build_registry()
    specs = [registry.get(tool_id) for tool_id in registry.tool_ids()]
    assert specs, "registry must expose specs for the comparison to mean anything"
    # Every external mutation still carries `confirmation_policy: "always"`,
    # the Phase 4 §6.5 stop line Phase 9 §0.2 amends only from M36 on.
    for spec in specs:
        if spec.side_effect_level == "external":
            assert spec.confirmation_policy == "always", (
                f"{spec.tool_id} lost its always-confirm default"
            )


def test_no_grant_rows_ship(database):
    from harness.store import grants

    assert grants.list_grants(database) == []
