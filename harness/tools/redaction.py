"""Provider-shape-specific redaction that runs before the generic observation
policy. Narrower by design: it recognizes one fixed, body-free listing shape
and edits only its named metadata fields, so `drop_redacted_results` stays the
fail-closed backstop.
"""

from __future__ import annotations

import json
from typing import Any

from harness.memory import secrets
from harness.tools import observation

_GMAIL_LISTING_FIELDS = frozenset(
    {"from", "label_ids", "message_id", "received_at", "subject", "thread_id"}
)
_GMAIL_REDACTABLE_FIELDS = (
    "from",
    "label_ids",
    "message_id",
    "received_at",
    "subject",
    "thread_id",
)


def _is_gmail_listing_item(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and set(item) == _GMAIL_LISTING_FIELDS
        and all(
            isinstance(item[field], str)
            for field in ("from", "message_id", "received_at", "subject", "thread_id")
        )
        and isinstance(item["label_ids"], list)
        and all(isinstance(label, str) for label in item["label_ids"])
    )


# Moved verbatim from gateway.py, whose file-level ignore masked this: the
# complexity is inherent to the per-field redact/wrap-check loop, not to the
# move. A pyproject.toml entry is out of scope for this module (A4.3); a
# narrower inline suppression is the fix that doesn't touch the logic.
def redact_gmail_listing_fields(envelope: Any) -> tuple[Any, int, list[str]]:  # noqa: C901
    """Redact unsafe Gmail metadata fields without erasing the message row.

    This exception is deliberately narrower than the generic MCP result
    policy: it recognizes only the bridge's fixed, body-free listing shape and
    only edits those named metadata fields.  An unknown field remains
    untouched here, so ``drop_redacted_results`` still removes the whole
    untrusted item as the fail-closed backstop.
    """
    if not isinstance(envelope, dict):
        return envelope, 0, []
    body = envelope.get("mcp_result")
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        return envelope, 0, []

    cleaned_results: list[Any] = []
    count = 0
    patterns: list[str] = []
    for item in body["results"]:
        if not _is_gmail_listing_item(item):
            cleaned_results.append(item)
            continue
        cleaned = dict(item)
        redacted_fields: list[str] = []
        for field in _GMAIL_REDACTABLE_FIELDS:
            value = cleaned.get(field)
            redacted, field_count, field_patterns = observation.redact_observation(value)
            if field_count:
                cleaned[field] = redacted
                redacted_fields.append(field)
                count += field_count
                patterns.extend(field_patterns)
            # The generic backstop scans a JSON-serialized row. JSON quotes
            # and trailing punctuation can push a short opaque value over the
            # entropy threshold even when scanning the raw field does not.
            # Reproduce that boundary one field at a time; when only the
            # wrapper makes it unsafe, replace the field wholesale so its safe
            # siblings and the fact that the message matched are not erased.
            wrapped = secrets.check(
                json.dumps({field: cleaned[field]}, ensure_ascii=False, default=str)
            )
            if wrapped is not None:
                cleaned[field] = ["[REDACTED]"] if field == "label_ids" else "[REDACTED]"
                if field not in redacted_fields:
                    redacted_fields.append(field)
                count += 1
                patterns.append(wrapped.pattern)
        if redacted_fields:
            cleaned["redacted_fields"] = redacted_fields
        cleaned_results.append(cleaned)

    if not count:
        return envelope, 0, []
    return (
        {**envelope, "mcp_result": {**body, "results": cleaned_results}},
        count,
        patterns,
    )


def results_are_empty(body: Any) -> bool:
    """Whether a scrubbed results body has nothing left to return.

    Both container shapes `observation._results_container` recognizes, in one
    place: the MCP branch tested both and the HTTP branch indexed `["results"]`
    unconditionally, which would raise on the bare-list shape rather than fail
    the observation closed.
    """
    return body == [] or (isinstance(body, dict) and body.get("results") == [])
