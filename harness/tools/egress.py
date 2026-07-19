"""Deny-by-default HTTPS executor for registry-declared external hosts."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from harness.config import EgressSettings
from harness.store import events
from harness.store.db import Database, transaction


class EgressDenied(ValueError):  # noqa: N818 - event/domain term from the build spec
    pass


Resolver = Callable[[str, int], list[tuple[Any, ...]]]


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

    def _authorize(
        self,
        url: str,
        declared_hosts: tuple[str, ...],
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
    ) -> str:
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
        try:
            resolved = self.resolver(host, parsed.port or 443)
        except OSError:
            self._deny(
                "resolution_failed",
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                host=host,
            )
        for item in resolved:
            address = item[4][0]
            ip = ipaddress.ip_address(address)
            if ip.is_private or ip.is_loopback or ip.is_link_local:
                self._deny(
                    "private_address",
                    trace_id=trace_id,
                    session_id=session_id,
                    task_id=task_id,
                    host=host,
                )
        return host

    def authorize(
        self,
        url: str,
        *,
        declared_hosts: tuple[str, ...],
        trace_id: str,
        session_id: str | None = None,
        task_id: str | None = None,
    ) -> str:
        """Apply policy without performing I/O or touching credentials."""
        return self._authorize(
            url,
            declared_hosts,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )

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
        host = self._authorize(
            url,
            declared_hosts,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )
        async with httpx.AsyncClient(
            transport=self.transport,
            follow_redirects=False,
            timeout=timeout_s,
        ) as client:
            response = await client.request(method, url, headers=headers, json=json, params=params)
        if response.is_redirect:
            self._deny(
                "redirect_denied",
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                host=host,
            )
        return response
