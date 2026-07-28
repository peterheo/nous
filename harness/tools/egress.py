"""Deny-by-default HTTPS executor for registry-declared external hosts."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from harness.config import EgressSettings
from harness.store import events
from harness.store.db import Database, transaction


class EgressDenied(ValueError):  # noqa: N818 - event/domain term from the build spec
    pass


# Tailscale's assigned ranges. Python's `ipaddress` does not treat RFC 6598
# CGNAT space as private, so without this an allowlisted *public* hostname
# that resolves into the tailnet would be reachable — the gap recorded on
# 2026-07-28. The IPv6 prefix is inside `fd00::/8` and so is already caught by
# `is_private`; it is named here so a ratified host can reach it too, rather
# than silently working over IPv4 only.
_TAILNET_RANGES = (
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),
)


def _is_tailnet(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(ip in network for network in _TAILNET_RANGES)


Resolver = Callable[[str, int], list[tuple[Any, ...]]]


def _pinned_url(url: str, address: str) -> str:
    """Rewrite the URL's host to the vetted literal address, keeping everything else."""
    parsed = urlsplit(url)
    ip = ipaddress.ip_address(address)
    literal = f"[{ip.compressed}]" if ip.version == 6 else ip.compressed
    netloc = f"{literal}:{parsed.port}" if parsed.port is not None else literal
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def _with_host_header(headers: dict[str, str] | None, url: str, host: str) -> dict[str, str]:
    """Restore the original ``Host`` on a request addressed to a raw IP."""
    port = urlsplit(url).port
    authority = f"{host}:{port}" if port is not None else host
    merged = {key: value for key, value in (headers or {}).items() if key.lower() != "host"}
    merged["Host"] = authority
    return merged


class EgressExecutor:
    def __init__(
        self,
        database: Database,
        settings: EgressSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
        dynamic_host_provider: Callable[[], tuple[str, ...]] | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.transport = transport
        self.resolver = resolver or (lambda host, port: socket.getaddrinfo(host, port))
        self.dynamic_host_provider = dynamic_host_provider or (lambda: ())
        # One long-lived client: every external call previously paid a fresh
        # TCP+TLS handshake. Built lazily so constructing an executor outside a
        # running loop stays free.
        self._client: httpx.AsyncClient | None = None

    def _http_client(self) -> httpx.AsyncClient:
        if self._client is None:
            # Redirect denial is policy, not a client default to be overridden;
            # the per-request timeout stays per request.
            self._client = httpx.AsyncClient(transport=self.transport, follow_redirects=False)
        return self._client

    async def aclose(self) -> None:
        """Release the pooled connections; called from the API lifespan."""
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    def _event(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
    ) -> None:
        with transaction(self.database) as connection:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                event_type=event_type,
                payload=payload,
            )

    def _deny(
        self,
        reason: str,
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
        host: str | None = None,
    ) -> None:
        self._event(
            "egress_denied",
            {"host": host, "reason": reason},
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )
        raise EgressDenied(reason)

    def _check_policy(
        self,
        url: str,
        declared_hosts: tuple[str, ...],
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
    ) -> tuple[str, int]:
        """Apply the name-level policy. No I/O; returns the host and port."""
        parsed = urlsplit(url)
        host = parsed.hostname
        if not self.settings.enabled:
            self._deny(
                "egress_disabled",
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                host=host,
            )
        if parsed.scheme != "https":
            self._deny(
                "https_required",
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                host=host,
            )
        allowed_hosts = set(self.settings.allowed_hosts) | set(self.dynamic_host_provider())
        if not host or host not in allowed_hosts or host not in declared_hosts:
            self._deny(
                "host_not_allowed",
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                host=host,
            )
        return host, parsed.port or 443

    def _vet_addresses(
        self,
        host: str,
        resolved: list[tuple[Any, ...]],
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
    ) -> str:
        """Reject any private answer and return the address to connect to.

        A tailnet answer is decided by exactly one rule: it is denied unless
        the host is named in `[egress].tailnet_hosts`, which is an
        operator-recorded ratification of one specific destination. Being on
        `allowed_hosts` is not enough — the point of the check is that a
        public hostname must not be able to point into the tailnet.

        Everything else keeps the original rule, and a ratified tailnet host
        gets no relief from it: RFC1918, loopback, and link-local stay denied
        for every host without exception.
        """
        vetted: str | None = None
        for item in resolved:
            address = item[4][0]
            ip = ipaddress.ip_address(address)
            if _is_tailnet(ip):
                if host not in self.settings.tailnet_hosts:
                    self._deny(
                        "tailnet_address",
                        trace_id=trace_id,
                        session_id=session_id,
                        task_id=task_id,
                        host=host,
                    )
            elif ip.is_private or ip.is_loopback or ip.is_link_local:
                self._deny(
                    "private_address",
                    trace_id=trace_id,
                    session_id=session_id,
                    task_id=task_id,
                    host=host,
                )
            if vetted is None:
                vetted = address
        if vetted is None:
            self._deny(
                "resolution_failed",
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                host=host,
            )
        assert vetted is not None
        return vetted

    def _authorize(
        self,
        url: str,
        declared_hosts: tuple[str, ...],
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
    ) -> tuple[str, str]:
        host, port = self._check_policy(
            url,
            declared_hosts,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )
        try:
            resolved = self.resolver(host, port)
        except OSError:
            self._deny(
                "resolution_failed",
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                host=host,
            )
        return host, self._vet_addresses(
            host,
            resolved,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )

    async def _authorize_async(
        self,
        url: str,
        declared_hosts: tuple[str, ...],
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
    ) -> tuple[str, str]:
        """Same policy as ``_authorize`` with the blocking resolve off the loop."""
        host, port = self._check_policy(
            url,
            declared_hosts,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )
        try:
            resolved = await asyncio.to_thread(self.resolver, host, port)
        except OSError:
            self._deny(
                "resolution_failed",
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                host=host,
            )
        return host, self._vet_addresses(
            host,
            resolved,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )

    def authorize(
        self,
        url: str,
        *,
        declared_hosts: tuple[str, ...],
        trace_id: str,
        session_id: str | None = None,
        task_id: str | None = None,
    ) -> str:
        """Apply policy without performing the request or touching credentials."""
        host, _address = self._authorize(
            url,
            declared_hosts,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )
        return host

    async def request(
        self,
        method: str,
        url: str,
        *,
        declared_hosts: tuple[str, ...],
        trace_id: str,
        session_id: str | None = None,
        task_id: str | None = None,
        timeout_s: float = 3.0,
        headers: dict[str, str] | None = None,
        json: object | None = None,
        params: dict[str, str] | None = None,
    ) -> httpx.Response:
        host, address = await self._authorize_async(
            url,
            declared_hosts,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )
        # The socket connects to the address that passed the private-IP check,
        # not to whatever the name resolves to a second time inside httpx. That
        # second lookup was a DNS-rebinding hole: an allowlisted host (or an
        # enabled MCP HTTP host) could answer public, pass, and then answer
        # 127.0.0.1 or a tailnet address in time for the connection. The
        # request still presents the real host name in `Host` and in the TLS
        # SNI, so certificate verification is unchanged.
        response = await self._http_client().request(
            method,
            _pinned_url(url, address),
            headers=_with_host_header(headers, url, host),
            json=json,
            params=params,
            timeout=timeout_s,
            extensions={"sni_hostname": host},
        )
        if response.is_redirect:
            self._deny(
                "redirect_denied",
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                host=host,
            )
        return response
