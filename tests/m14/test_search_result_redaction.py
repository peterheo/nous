"""Per-result redaction: one dirty search result costs that result, not the tool.

A detector hit inside a single results[] item drops the item and emits
`tool_result_redacted`; the remaining clean results stay usable evidence. The
whole tool still fails with `secret_detected` only when nothing survives or
the envelope outside results[] matches."""

from __future__ import annotations

import json
import socket

import httpx
import pytest

from harness.config import CredentialSettings, EgressSettings
from harness.store import db, events, tasks
from harness.tools.builtin import build_registry
from harness.tools.credentials import KeychainCredentials
from harness.tools.egress import EgressExecutor
from harness.tools.external import register_external_tools
from harness.tools.gateway import ToolGateway
from tests.m14.test_verifiable_external import _running_task

SECRET = "aB3$dE5&gH7*jK9@mN1#pQ4%tV6!xZ8"


def public_resolver(_host, _port):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


class CredentialResult:
    returncode = 0
    stdout = "fixture-credential\n"
    stderr = ""


def _gateway(tmp_path, body):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    registry = build_registry(allowed_hosts=("api.example.com",))
    register_external_tools(
        registry, search_host="api.example.com", reminder_host="api.example.com"
    )
    gateway = ToolGateway(
        database,
        registry,
        tmp_path,
        egress=EgressExecutor(
            database,
            EgressSettings(enabled=True, allowed_hosts=("api.example.com",)),
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)),
            resolver=public_resolver,
        ),
        credentials=KeychainCredentials(
            database, CredentialSettings(), runner=lambda *args, **kwargs: CredentialResult()
        ),
    )
    return database, registry, gateway


async def _run_search(database, registry, gateway):
    task, step = _running_task(database, "web_search")
    spec = registry.get("web_search")
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="web_search",
        arguments={"query": "dinner"},
        idempotency_key="search-redaction",
        trace_id="trace_test",
        external_disclosure=spec.disclosure(
            host="api.example.com", opt_in_source="config:egress.enabled"
        ),
    )
    return await gateway.execute(
        "web_search",
        action.arguments,
        allowed_tools={"web_search"},
        trace_id="trace_test",
        session_id=None,
        action_id=action.action_id,
        task_id=task.task_id,
        idempotency_key=action.idempotency_key,
    )


@pytest.mark.asyncio
async def test_one_dirty_result_is_dropped_and_the_rest_stay_usable(tmp_path):
    body = {
        "results": [
            {"title": "Clean place", "url": "https://example.com/restaurants"},
            {"title": "Dirty item", "url": f"https://example.com/hooks/{SECRET}"},
            {"title": "Also clean", "url": "https://example.com/dining-guide"},
        ]
    }
    database, registry, gateway = _gateway(tmp_path, body)
    result = await _run_search(database, registry, gateway)

    assert result.ok is True
    returned = result.output["body"]["results"]
    assert [item["title"] for item in returned] == ["Clean place", "Also clean"]
    assert result.output["body"]["redacted_results"] == 1
    assert SECRET not in json.dumps(result.output)

    redaction_events = [
        event for event in events.list_events(database) if event.type == "tool_result_redacted"
    ]
    assert len(redaction_events) == 1
    assert redaction_events[0].payload == {
        "tool_id": "web_search",
        "dropped": 1,
        "patterns": ["high_entropy"],
    }
    store_text = (tmp_path / "harness.db").read_bytes().decode("utf-8", errors="ignore")
    assert SECRET not in store_text


@pytest.mark.asyncio
async def test_all_results_dirty_still_fails_secret_detected(tmp_path):
    body = {"results": [{"title": "Dirty", "url": f"https://example.com/hooks/{SECRET}"}]}
    database, registry, gateway = _gateway(tmp_path, body)
    result = await _run_search(database, registry, gateway)

    assert result.ok is False
    assert result.error == "secret_detected"
    assert result.output == {
        "redacted": True,
        "secret_pattern": "high_entropy",
        "status_code": 200,
    }


@pytest.mark.asyncio
async def test_secret_outside_results_is_redacted_in_place(tmp_path):
    body = {
        "provider_note": f"debug token {SECRET}",
        "results": [{"title": "Clean", "url": "https://example.com/list"}],
    }
    database, registry, gateway = _gateway(tmp_path, body)
    result = await _run_search(database, registry, gateway)

    assert result.ok is True
    assert result.error is None
    assert result.output["body"]["provider_note"] == "debug token [REDACTED]"
