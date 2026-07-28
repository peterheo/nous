"""Egress policy (invariant 3), by equivalence class.

One representative per class, with the class named. Fifteen spellings of
loopback prove no more than one does, and the extra fourteen make the file
harder to read when it fails.

The denial is layered: the name-level policy (scheme, allowlist, declared
hosts) runs before any I/O, and the address-level policy vets every
resolved answer and then pins the connection to the vetted literal — so a
name that resolves differently on the second lookup cannot be reached.

*Budget note:* this file carries `tests/security/` past its ~35-function
envelope. The overage is the tailnet ratification path (DECISIONS.md
2026-07-28), which is an authorization decision on the egress boundary —
one of the six paths `tests/CLAUDE.md` says justifies near-exhaustive
negative coverage. Four of the five added functions are denials: unratified,
ratified-but-for-another-host, ratified-yet-still-private, and an
orphaned ratification that fails at load.
"""

from __future__ import annotations

import socket

import httpx
import pytest

from harness.config import EgressSettings
from harness.store import events
from harness.tools.egress import EgressDenied, EgressExecutor

TRACE = "trace_ssrf"
ALLOWED = "api.example.test"


def resolver_for(address: str):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    return lambda host, port: [(family, socket.SOCK_STREAM, 6, "", (address, port))]


def executor(
    database,
    *,
    address="93.184.216.34",
    enabled=True,
    hosts=(ALLOWED,),
    tailnet_hosts=(),
    transport=None,
):
    return EgressExecutor(
        database,
        EgressSettings(enabled=enabled, allowed_hosts=hosts, tailnet_hosts=tailnet_hosts),
        transport=transport or httpx.MockTransport(lambda request: httpx.Response(200, json={})),
        resolver=resolver_for(address),
    )


async def attempt(executor_, url=f"https://{ALLOWED}/x", declared=(ALLOWED,)):
    return await executor_.request(
        "GET",
        url,
        declared_hosts=declared,
        trace_id=TRACE,
        session_id=None,
        task_id=None,
    )


def denials(database):
    return [e.payload["reason"] for e in events.list_events(database) if e.type == "egress_denied"]


# --------------------------------------------------------------------------
# Address classes — every one denied
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "equivalence_class"),
    [
        ("127.0.0.1", "loopback"),
        ("::1", "loopback v6"),
        ("0.0.0.0", "unspecified"),
        ("169.254.169.254", "link-local cloud metadata"),
        ("10.0.0.5", "RFC1918 /8"),
        ("172.16.0.5", "RFC1918 /12"),
        ("192.168.1.5", "RFC1918 /16"),
        ("::ffff:127.0.0.1", "IPv6-mapped IPv4 loopback"),
        ("fd00::1", "IPv6 unique local"),
        ("fe80::1", "IPv6 link-local"),
    ],
)
async def test_a_private_destination_is_denied_whatever_it_is_called(
    database, address, equivalence_class
):
    """The name is on the allowlist; the address it resolves to is not
    reachable. This is the check that stops an allowlisted hostname from
    becoming a route into the LAN."""
    with pytest.raises(EgressDenied):
        await attempt(executor(database, address=address))

    assert denials(database) == ["private_address"], equivalence_class


@pytest.mark.parametrize(
    ("address", "equivalence_class"),
    [
        ("100.64.0.1", "CGNAT lower bound"),
        ("100.101.102.103", "CGNAT interior — a typical Tailscale address"),
        ("100.127.255.254", "CGNAT upper bound"),
        ("fd7a:115c:a1e0::1", "Tailscale IPv6 prefix"),
    ],
)
async def test_a_tailnet_address_is_denied_unless_the_host_is_ratified(
    database, address, equivalence_class
):
    """The gap recorded on 2026-07-28, now closed. Python's ``ipaddress``
    does not classify RFC 6598 CGNAT as private, so being on the allowlist
    was previously enough for a public hostname to reach the tailnet.

    Membership in ``allowed_hosts`` is deliberately *not* enough: the whole
    point is that a public name must not be able to point inside the tailnet.
    """
    with pytest.raises(EgressDenied):
        await attempt(executor(database, address=address))

    assert denials(database) == ["tailnet_address"], equivalence_class


async def test_ratifying_one_host_does_not_ratify_another(database):
    """The exception is keyed on the host being connected to, not on the
    fact that some tailnet host was ratified somewhere in the config."""
    other = "some.other.host.test"

    with pytest.raises(EgressDenied):
        await attempt(
            executor(
                database,
                address="100.101.102.103",
                hosts=(ALLOWED, other),
                tailnet_hosts=(other,),
            )
        )

    assert denials(database) == ["tailnet_address"]


@pytest.mark.parametrize("address", ["100.101.102.103", "fd7a:115c:a1e0::1"])
async def test_a_ratified_tailnet_host_may_reach_the_tailnet(database, address):
    """The reminders service is tailscale-served, so the deny rule needs a
    narrow exception or `create_reminder` stops working. It is per-host and
    operator-recorded (`[egress].tailnet_hosts`, DECISIONS.md 2026-07-28)."""
    response = await attempt(executor(database, address=address, tailnet_hosts=(ALLOWED,)))

    assert response.status_code == 200
    assert denials(database) == []


@pytest.mark.parametrize("address", ["10.0.0.5", "192.168.1.5", "127.0.0.1", "169.254.169.254"])
async def test_ratification_grants_nothing_beyond_the_tailnet(database, address):
    """A ratified host gets to reach the tailnet and nothing else. If the
    exception widened to every private range it would be a hole rather than
    a door."""
    with pytest.raises(EgressDenied):
        await attempt(executor(database, address=address, tailnet_hosts=(ALLOWED,)))

    assert denials(database) == ["private_address"]


def test_the_default_posture_ratifies_nothing_and_orphans_fail_at_load():
    """A deployment that does not need the tailnet cannot reach it by
    accident, and a host ratified but never allowlisted fails at boot rather
    than being silently inert until the first reminder."""
    assert EgressSettings().tailnet_hosts == ()

    with pytest.raises(ValueError, match="tailnet_hosts not in allowed_hosts"):
        EgressSettings(allowed_hosts=(ALLOWED,), tailnet_hosts=("never.allowlisted.test",))


async def test_dns_rebinding_cannot_win_the_second_lookup(database):
    """The connection is pinned to the literal address that was vetted, so a
    name that answers publicly once and privately later is never reached at
    the private answer."""
    seen: list[str] = []

    def transport_handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={})

    await attempt(
        executor(
            database,
            address="93.184.216.34",
            transport=httpx.MockTransport(transport_handler),
        )
    )

    assert seen == ["https://93.184.216.34/x"], "the request was not pinned to the vetted address"
    assert denials(database) == []


async def test_the_original_host_header_survives_pinning(database):
    """Pinning must not break virtual hosting, or every allowlisted provider
    would start returning the wrong site."""
    captured: list[str] = []

    def transport_handler(request: httpx.Request) -> httpx.Response:
        captured.append(request.headers.get("host", ""))
        return httpx.Response(200, json={})

    await attempt(executor(database, transport=httpx.MockTransport(transport_handler)))

    assert captured == [ALLOWED]


# --------------------------------------------------------------------------
# Name-level policy, before any I/O
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "declared", "reason"),
    [
        (f"http://{ALLOWED}/x", (ALLOWED,), "https_required"),
        ("https://exfiltration.example.test/x", (ALLOWED,), "host_not_allowed"),
        # On the config allowlist but not declared by the tool: a tool cannot
        # reach a host it never disclosed.
        (f"https://{ALLOWED}/x", ("other.example.test",), "host_not_allowed"),
        # Userinfo trick: the real host is the exfiltration domain.
        (f"https://{ALLOWED}@exfiltration.example.test/x", (ALLOWED,), "host_not_allowed"),
    ],
)
async def test_the_name_level_policy_denies_before_resolving(database, url, declared, reason):
    with pytest.raises(EgressDenied):
        await attempt(executor(database), url=url, declared=declared)

    assert denials(database) == [reason]


async def test_egress_is_closed_when_the_switch_is_off(database):
    """The default posture. An allowlisted host is still unreachable."""
    with pytest.raises(EgressDenied):
        await attempt(executor(database, enabled=False))

    assert denials(database) == ["egress_disabled"]


async def test_a_redirect_is_denied_outright_not_merely_unfollowed(database):
    """Following one would let an allowlisted host hand off to anywhere
    after every check has already passed. Denying rather than returning the
    302 also stops a caller from following it themselves."""
    redirecting = httpx.MockTransport(
        lambda request: httpx.Response(302, headers={"location": "https://evil.example.test/"})
    )

    with pytest.raises(EgressDenied):
        await attempt(executor(database, transport=redirecting))

    assert denials(database) == ["redirect_denied"]


async def test_a_denial_is_recorded_without_the_url_or_its_query(database):
    """The event says which host and why. A full URL in an audit row would
    put whatever the model put in the query string into the log."""
    with pytest.raises(EgressDenied):
        await attempt(
            executor(database), url="https://exfiltration.example.test/x?token=supersecret"
        )

    (event,) = [e for e in events.list_events(database) if e.type == "egress_denied"]
    assert event.payload["reason"] == "host_not_allowed"
    assert "supersecret" not in str(event.payload)
