"""Execution-time access to credentials: macOS Keychain or a root-only file store."""

from __future__ import annotations

import stat
import subprocess
from collections.abc import Callable
from pathlib import Path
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


class FileCredentials:
    """One secret per file at `<file_root>/<tool_id>`, readable by owner only.

    Linux deployment substitute for the macOS keychain (DECISIONS.md entry);
    emits the same `credential_accessed` event with the service name only.
    """

    def __init__(self, database: Database, settings: CredentialSettings) -> None:
        if not settings.file_root:
            raise ValueError("credentials.file_root is required when source is 'file'")
        self.database = database
        self.settings = settings
        self.root = Path(settings.file_root).expanduser().resolve()

    def fetch(
        self,
        tool_id: str,
        *,
        trace_id: str,
        session_id: str | None = None,
        task_id: str | None = None,
    ) -> str:
        service = f"{self.settings.keychain_service_prefix}/{tool_id}"
        with transaction(self.database) as connection:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                event_type="credential_accessed",
                payload={"service": service},
            )
        path = (self.root / tool_id).resolve()
        if path.parent != self.root:
            raise CredentialUnavailable(f"credential unavailable for service {service}")
        try:
            mode = path.stat().st_mode
            if mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise CredentialUnavailable(f"credential unavailable for service {service}")
            value = path.read_text().rstrip("\r\n")
        except OSError as error:
            raise CredentialUnavailable(f"credential unavailable for service {service}") from error
        if not value:
            raise CredentialUnavailable(f"credential unavailable for service {service}")
        return value


def build_credentials(
    database: Database, settings: CredentialSettings
) -> KeychainCredentials | FileCredentials:
    if settings.source == "keychain":
        return KeychainCredentials(database, settings)
    if settings.source == "file":
        return FileCredentials(database, settings)
    raise ValueError(f"unknown credentials source {settings.source!r}")
