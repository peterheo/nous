"""Ratified Phase 4 external tool declarations.

Handlers only construct requests. The gateway owns credentials, network I/O,
policy events, output caps, and persistence boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from harness.tools.registry import ToolRegistry, ToolSpec


@dataclass(frozen=True, slots=True)
class ExternalRequest:
    method: str
    url: str
    headers: dict[str, str] | None = None
    json_body: object | None = None
    params: dict[str, str] | None = None


def _web_search(host: str):
    def handler(_workspace: Path, arguments: dict[str, Any]) -> ExternalRequest:
        return ExternalRequest("GET", f"https://{host}/search", params={"q": arguments["query"]})

    return handler


def _web_fetch(_workspace: Path, arguments: dict[str, Any]) -> ExternalRequest:
    return ExternalRequest("GET", arguments["url"])


def _create_reminder(host: str):
    def handler(_workspace: Path, arguments: dict[str, Any]) -> ExternalRequest:
        body = {
            "title": arguments["title"],
            "remind_at": arguments["remind_at"],
            "idempotency_key": arguments["_idempotency_key"],
        }
        if "notes" in arguments:
            body["notes"] = arguments["notes"]
        return ExternalRequest(
            "POST",
            f"https://{host}/reminders",
            headers={"Idempotency-Key": arguments["_idempotency_key"]},
            json_body=body,
        )

    return handler


def _verify_reminder(host: str):
    def handler(_workspace: Path, arguments: dict[str, Any]) -> ExternalRequest:
        key = quote(arguments["_idempotency_key"], safe="")
        return ExternalRequest("GET", f"https://{host}/reminders/by-idempotency/{key}")

    return handler


def register_external_tools(
    registry: ToolRegistry, *, search_host: str, reminder_host: str
) -> None:
    allowed = tuple(sorted(registry.allowed_hosts))
    if search_host not in registry.allowed_hosts:
        raise ValueError("search host is not egress-allowlisted")
    if reminder_host not in registry.allowed_hosts:
        raise ValueError("reminder host is not egress-allowlisted")
    registry.register(
        ToolSpec(
            tool_id="web_search",
            description="Search current public information through the configured provider.",
            input_schema={
                "type": "object",
                "required": ["query"],
                "additionalProperties": False,
                "properties": {"query": {"type": "string", "maxLength": 400}},
            },
            handler=_web_search(search_host),
            verify=_web_search(search_host),
            receipt_class="verifiable",
            side_effect_level="external",
            provider="Configured web provider",
            hosts=(search_host,),
            data_categories=("search query",),
            credential_required=True,
            parallel_safe=True,
            external_read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="web_fetch",
            description=(
                "Fetch one HTTPS source from the exact-host allowlist: "
                f"{', '.join(allowed)}. It cannot fetch any other host, so it never works "
                "for arbitrary pages such as search-result URLs; plan a registered "
                "content-fetch tool for those."
            ),
            input_schema={
                "type": "object",
                "required": ["url"],
                "additionalProperties": False,
                "properties": {"url": {"type": "string", "maxLength": 8192, "format": "https_url"}},
            },
            handler=_web_fetch,
            verify=_web_fetch,
            receipt_class="verifiable",
            side_effect_level="external",
            provider="Allowlisted web host",
            hosts=allowed,
            data_categories=("requested URL",),
            parallel_safe=True,
            external_read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="create_reminder",
            description=(
                "Create a reminder with the configured external provider. remind_at must be a "
                "timezone-aware RFC3339 timestamp such as 2026-08-01T13:00:00Z."
            ),
            input_schema={
                "type": "object",
                "required": ["title", "remind_at"],
                "additionalProperties": False,
                "properties": {
                    "title": {
                        "type": "string",
                        "maxLength": 512,
                        "description": "Reminder title.",
                    },
                    "remind_at": {
                        "type": "string",
                        "maxLength": 128,
                        "description": "Timezone-aware RFC3339 timestamp.",
                    },
                    "notes": {
                        "type": "string",
                        "maxLength": 4096,
                        "description": "Optional reminder notes.",
                    },
                },
            },
            handler=_create_reminder(reminder_host),
            verify=_verify_reminder(reminder_host),
            receipt_class="verifiable",
            side_effect_level="external",
            confirmation_policy="always",
            provider="Configured reminder provider",
            hosts=(reminder_host,),
            data_categories=("reminder title", "reminder time", "reminder notes"),
            credential_required=True,
        )
    )
