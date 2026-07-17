from __future__ import annotations

import socket
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from harness.config import CredentialSettings, EgressSettings, ProviderSettings, Settings
from harness.store import db, events
from harness.tools.credentials import KeychainCredentials
from harness.tools.egress import EgressDenied, EgressExecutor
from harness.tools.registry import ToolRegistrationError, ToolRegistry, ToolSpec


def _external_spec(*, host: str = "api.example.com", receipt_class: str = "verifiable"):
    return ToolSpec(
        tool_id="external_fixture",
        description="External fixture",
        input_schema={"type": "object", "additionalProperties": False},
        handler=lambda _workspace, _arguments: {},
        receipt_class=receipt_class,
        side_effect_level="external",
        confirmation_policy="always",
        provider="Example",
        hosts=(host,),
        data_categories=("fixture input",),
        verify=(lambda _workspace, _arguments: {"status": "completed"}),
    )


def test_phase4_defaults_and_migration(tmp_path):
    settings = Settings()
    assert settings.egress == EgressSettings(enabled=False, allowed_hosts=())
    assert settings.providers == ProviderSettings(search_host="", reminder_host="")
    assert settings.credentials == CredentialSettings(keychain_service_prefix="nous-harness")

    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    with database.connect() as connection:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(external_calls)")}
        checkpoint_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='checkpoints'"
        ).fetchone()["sql"]
    assert {
        "call_id",
        "action_id",
        "provider",
        "host",
        "data_categories",
        "opt_in_source",
    } <= columns
    assert "waiting_for_external_condition" in checkpoint_sql


def test_registry_requires_allowlisted_disclosure_and_verifier():
    registry = ToolRegistry(allowed_hosts={"api.example.com"})
    registry.register(_external_spec())
    assert registry.get("external_fixture").max_retries == 1
    fire_registry = ToolRegistry(allowed_hosts={"api.example.com"})
    fire_registry.register(replace(_external_spec(receipt_class="fire_and_forget"), verify=None))
    assert fire_registry.get("external_fixture").max_retries == 0

    with pytest.raises(ToolRegistrationError, match="host_not_allowlisted"):
        ToolRegistry(allowed_hosts={"example.com"}).register(_external_spec())
    with pytest.raises(ToolRegistrationError, match="verify handler"):
        ToolRegistry(allowed_hosts={"api.example.com"}).register(
            replace(_external_spec(), verify=None)
        )


@pytest.mark.asyncio
async def test_egress_is_disabled_by_default_and_records_denial(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    executor = EgressExecutor(
        database,
        EgressSettings(),
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
    )
    with pytest.raises(EgressDenied, match="egress_disabled"):
        await executor.request(
            "GET",
            "https://api.example.com/value",
            declared_hosts=("api.example.com",),
            trace_id="trace_test",
        )
    assert any(event.type == "egress_denied" for event in events.list_events(database))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://api.example.com/value", "https_required"),
        ("https://sub.api.example.com/value", "host_not_allowed"),
        ("https://other.example/value", "host_not_allowed"),
    ],
)
async def test_egress_requires_https_and_exact_host(tmp_path, url, reason):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    executor = EgressExecutor(
        database,
        EgressSettings(enabled=True, allowed_hosts=("api.example.com",)),
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        resolver=lambda _host, _port: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    with pytest.raises(EgressDenied, match=reason):
        await executor.request(
            "GET", url, declared_hosts=("api.example.com",), trace_id="trace_test"
        )


@pytest.mark.asyncio
async def test_egress_rejects_private_resolution_and_redirect(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    settings = EgressSettings(enabled=True, allowed_hosts=("api.example.com",))
    private = EgressExecutor(
        database,
        settings,
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        resolver=lambda _host, _port: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        ],
    )
    with pytest.raises(EgressDenied, match="private_address"):
        await private.request(
            "GET",
            "https://api.example.com",
            declared_hosts=("api.example.com",),
            trace_id="trace_test",
        )

    redirect = EgressExecutor(
        database,
        settings,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(302, headers={"location": "https://evil.example/"})
        ),
        resolver=lambda _host, _port: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    with pytest.raises(EgressDenied, match="redirect_denied"):
        await redirect.request(
            "GET",
            "https://api.example.com",
            declared_hosts=("api.example.com",),
            trace_id="trace_test",
        )


def test_keychain_fetch_emits_service_name_only(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    secret = "Bearer phase4-secret-value"

    class Result:
        returncode = 0
        stdout = secret + "\n"
        stderr = ""

    credentials = KeychainCredentials(
        database,
        CredentialSettings(),
        runner=lambda *args, **kwargs: Result(),
    )
    assert credentials.fetch("external_fixture", trace_id="trace_test") == secret
    store_text = Path(database.path).read_bytes().decode("utf-8", errors="ignore")
    assert secret not in store_text
    credential_events = [
        event for event in events.list_events(database) if event.type == "credential_accessed"
    ]
    assert credential_events[-1].payload == {"service": "nous-harness/external_fixture"}
