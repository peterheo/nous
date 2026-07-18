"""File-backed credential source for hosts without the macOS keychain.

Recorded as a spec deviation in DECISIONS.md: BUILD_SPEC_PHASE4 §2 assumes
`/usr/bin/security`, which does not exist on the Linux deployment host.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.config import CredentialSettings
from harness.store import db, events
from harness.tools.credentials import (
    CredentialUnavailable,
    FileCredentials,
    KeychainCredentials,
    build_credentials,
)


def _database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    return database


def _settings(tmp_path) -> CredentialSettings:
    return CredentialSettings(source="file", file_root=str(tmp_path / "secrets"))


def _write_secret(root: Path, tool_id: str, value: str, mode: int = 0o600) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / tool_id
    path.write_text(value)
    path.chmod(mode)
    return path


def test_file_fetch_returns_value_and_emits_service_name_only(tmp_path):
    database = _database(tmp_path)
    settings = _settings(tmp_path)
    secret = "phase4-file-secret-value"
    _write_secret(Path(settings.file_root), "external_fixture", secret + "\n")

    credentials = FileCredentials(database, settings)
    assert credentials.fetch("external_fixture", trace_id="trace_test") == secret

    store_text = Path(database.path).read_bytes().decode("utf-8", errors="ignore")
    assert secret not in store_text
    credential_events = [
        event for event in events.list_events(database) if event.type == "credential_accessed"
    ]
    assert credential_events[-1].payload == {"service": "nous-harness/external_fixture"}


def test_file_fetch_missing_or_empty_is_unavailable(tmp_path):
    database = _database(tmp_path)
    settings = _settings(tmp_path)
    credentials = FileCredentials(database, settings)

    with pytest.raises(CredentialUnavailable):
        credentials.fetch("external_fixture", trace_id="trace_test")

    _write_secret(Path(settings.file_root), "external_fixture", "\n")
    with pytest.raises(CredentialUnavailable):
        credentials.fetch("external_fixture", trace_id="trace_test")


def test_file_fetch_rejects_group_or_world_readable(tmp_path):
    database = _database(tmp_path)
    settings = _settings(tmp_path)
    _write_secret(Path(settings.file_root), "external_fixture", "value", mode=0o644)

    credentials = FileCredentials(database, settings)
    with pytest.raises(CredentialUnavailable):
        credentials.fetch("external_fixture", trace_id="trace_test")


def test_file_fetch_rejects_tool_id_escaping_root(tmp_path):
    database = _database(tmp_path)
    settings = _settings(tmp_path)
    outside = tmp_path / "outside"
    outside.write_text("value")
    outside.chmod(0o600)

    credentials = FileCredentials(database, settings)
    with pytest.raises(CredentialUnavailable):
        credentials.fetch("../outside", trace_id="trace_test")


def test_build_credentials_selects_backend(tmp_path):
    database = _database(tmp_path)
    assert isinstance(
        build_credentials(database, CredentialSettings()),
        KeychainCredentials,
    )
    assert isinstance(
        build_credentials(database, _settings(tmp_path)),
        FileCredentials,
    )
    with pytest.raises(ValueError):
        build_credentials(database, CredentialSettings(source="file"))
    with pytest.raises(ValueError):
        build_credentials(database, CredentialSettings(source="vault"))
