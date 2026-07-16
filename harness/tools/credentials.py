"""Execution-time access to macOS Keychain credentials."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from typing import Any

from harness.config import CredentialSettings
from harness.store import events
from harness.store.db import Database, transaction


class CredentialUnavailable(RuntimeError):  # noqa: N818 - domain state, not a suffixable error
    pass


class KeychainCredentials:
    def __init__(
        self,
        database: Database,
        settings: CredentialSettings,
        *,
        runner: Callable[..., Any] = subprocess.run,
    ) -> None:
        self.database = database
        self.settings = settings
        self.runner = runner

    def fetch(
        self,
        tool_id: str,
        *,
        trace_id: str,
        session_id: str | None = None,
        task_id: str | None = None,
    ) -> str:
        service = f"{self.settings.keychain_service_prefix}/{tool_id}"
        result = self.runner(
            ["/usr/bin/security", "find-generic-password", "-s", service, "-w"],
            capture_output=True,
            text=True,
            check=False,
        )
        with transaction(self.database) as connection:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                event_type="credential_accessed",
                payload={"service": service},
            )
        if result.returncode != 0:
            raise CredentialUnavailable(f"credential unavailable for service {service}")
        value = result.stdout.rstrip("\r\n")
        if not value:
            raise CredentialUnavailable(f"credential unavailable for service {service}")
        return value
