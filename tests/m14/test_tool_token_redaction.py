from __future__ import annotations

import json

import pytest

from harness.memory import secrets
from harness.store import events
from tests.m14.test_search_result_redaction import SECRET, _gateway, _run_search


def test_redact_replaces_explicit_entropy_and_url_segment_matches():
    entropy_token = "aB3$dE5&gH7*jK9@mN1#pQ4%tV6!xZ8"
    path_token = "vT4xQ9pL2mN7kR5sW8yC3dF6"
    value = (
        "Authorization: Bearer phase4-secret-value\n"
        f"opaque {entropy_token}\n"
        f"source https://example.com/docs/{path_token}/weather"
    )

    redacted = secrets.redact(value)

    assert redacted.value == (
        "Authorization: [REDACTED]\n"
        "opaque [REDACTED]\n"
        "source https://example.com/docs/[REDACTED]/weather"
    )
    assert redacted.count == 3
    assert redacted.patterns == ("bearer_token", "high_entropy", "high_entropy")
    assert secrets.check(redacted.value) is None


def test_redact_leaves_clean_text_byte_identical():
    value = "Falls Church is partly cloudy with a light southwest breeze."

    redacted = secrets.redact(value)

    assert redacted.value == value
    assert redacted.count == 0
    assert redacted.patterns == ()


@pytest.mark.asyncio
async def test_tool_observation_redacts_tokens_and_persists_only_safe_metadata(tmp_path):
    body = {
        "provider_note": f"debug token {SECRET}",
        "results": [{"title": "Clean", "url": "https://example.com/list"}],
    }
    database, registry, gateway = _gateway(tmp_path, body)

    result = await _run_search(database, registry, gateway)

    assert result.ok is True
    assert result.output["body"]["provider_note"] == "debug token [REDACTED]"
    assert SECRET not in json.dumps(result.output)
    token_events = [
        event for event in events.list_events(database) if event.type == "tool_tokens_redacted"
    ]
    assert len(token_events) == 1
    assert token_events[0].payload == {
        "tool_id": "web_search",
        "count": 1,
        "patterns": ["high_entropy"],
    }
    store_text = (tmp_path / "harness.db").read_bytes().decode("utf-8", errors="ignore")
    assert SECRET not in store_text


@pytest.mark.asyncio
async def test_redaction_density_above_default_fails_whole_without_leaking(tmp_path):
    tokens = [f"aB3$dE5&gH7*jK9@mN1#pQ4%tV6!xZ8-{index}" for index in range(11)]
    body = {"document": " ".join(tokens)}
    database, registry, gateway = _gateway(tmp_path, body)

    result = await _run_search(database, registry, gateway)

    assert result.ok is False
    assert result.error == "secret_detected"
    assert result.output["redacted"] is True
    assert all(token not in result.observation() for token in tokens)
    token_event = next(
        event for event in events.list_events(database) if event.type == "tool_tokens_redacted"
    )
    assert token_event.payload == {
        "tool_id": "web_search",
        "count": 11,
        "patterns": ["high_entropy"],
    }
    store_text = (tmp_path / "harness.db").read_bytes().decode("utf-8", errors="ignore")
    assert all(token not in store_text for token in tokens)


@pytest.mark.asyncio
async def test_redaction_rescan_backstop_fails_a_still_dirty_observation(tmp_path, monkeypatch):
    body = {"document": f"unsafe {SECRET}"}
    database, registry, gateway = _gateway(tmp_path, body)

    monkeypatch.setattr(
        secrets,
        "redact",
        lambda value: secrets.Redaction(value=value, count=0, patterns=()),
    )
    result = await _run_search(database, registry, gateway)

    assert result.ok is False
    assert result.error == "secret_detected"
    assert result.output["redacted"] is True
    assert SECRET not in result.observation()
    store_text = (tmp_path / "harness.db").read_bytes().decode("utf-8", errors="ignore")
    assert SECRET not in store_text


@pytest.mark.asyncio
async def test_serialized_envelope_match_gets_a_safe_replacement_pass(tmp_path, monkeypatch):
    body = {"document": f"unsafe\n{SECRET}\nsafe"}
    database, registry, gateway = _gateway(tmp_path, body)
    original_redact = secrets.redact

    def serialized_only(value):
        if "\\n" in value:
            return original_redact(value)
        return secrets.Redaction(value=value, count=0, patterns=())

    monkeypatch.setattr(secrets, "redact", serialized_only)
    result = await _run_search(database, registry, gateway)

    assert result.ok is True
    assert result.output["body"]["document"] == "[REDACTED]"
    assert SECRET not in result.observation()


@pytest.mark.asyncio
async def test_invalid_serialized_replacement_fails_closed(tmp_path, monkeypatch):
    body = {"document": f"unsafe\n{SECRET}\nsafe"}
    database, registry, gateway = _gateway(tmp_path, body)

    def invalid_serialized_replacement(value):
        if "\\n" in value:
            return secrets.Redaction(value='"', count=1, patterns=("high_entropy",))
        return secrets.Redaction(value=value, count=0, patterns=())

    monkeypatch.setattr(secrets, "redact", invalid_serialized_replacement)
    result = await _run_search(database, registry, gateway)

    assert result.ok is False
    assert result.error == "secret_detected"
    assert result.output["redacted"] is True
    assert SECRET not in result.observation()
    store_text = (tmp_path / "harness.db").read_bytes().decode("utf-8", errors="ignore")
    assert SECRET not in store_text
