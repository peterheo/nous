"""Turning a raw tool output into the bounded, redacted observation.

This is the last gate before a tool result becomes model-visible text, and it
is pure: no database, no events, no I/O. The gateway owns the audit record and
calls :func:`normalize` for the decision, so the redaction rules can be
exercised directly without executing a tool.

Order is the contract. Secrets are removed before the output is capped, so a
cap can never be what hides a detector hit, and the density cutoff is applied
to the post-redaction count so a body that needed many redactions fails closed
rather than arriving mostly-scrubbed.

The cap shrinks by dropping whole results before it falls back to cutting
text. `normalized.output` becomes the receipt's `output`, so this is the last
gate before a tool result is both read by the model and cited by a completion
criterion, and a body cut mid-token serves neither.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from harness.memory import secrets

__all__ = [
    "Normalized",
    "ResultsFilter",
    "cap_output",
    "drop_redacted_results",
    "normalize",
    "redact_observation",
]


@dataclass(frozen=True, slots=True)
class ResultsFilter:
    """What scrubbing a results[] body cost it, split by what the caller does.

    ``dropped`` items are gone and are evidence of a credential; the gateway
    fails the call when nothing survives them. ``redacted`` counts hits inside
    items that were *kept*, which would otherwise go unaudited: the items reach
    :func:`normalize` already clean, so its own scrub finds nothing left to
    report.
    """

    output: Any
    dropped: int
    dropped_patterns: list[str]
    redacted: int
    redacted_patterns: list[str]


@dataclass(frozen=True, slots=True)
class Normalized:
    """The observation the gateway will record, plus what it must audit."""

    output: Any
    truncated: bool
    failure_reason: str | None
    redaction_count: int = 0
    redaction_patterns: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.failure_reason is None


def _encoded_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _results_container(output: Any) -> tuple[str, dict[str, Any] | None, list[Any]] | None:
    """The list-shaped results body, in the one vocabulary both readers use.

    ``drop_redacted_results`` drops the items that hit the detector and
    ``cap_output`` drops the items that do not fit; a shape only one of them
    recognized would be scrubbed but not projected, or the reverse. Returns
    ``(container, body, results)`` with ``body`` ``None`` when the container is
    itself the list.
    """
    if not isinstance(output, dict):
        return None
    for container in ("body", "mcp_result"):
        body = output.get(container)
        if isinstance(body, list):
            return container, None, body
        if isinstance(body, dict) and isinstance(body.get("results"), list):
            return container, body, body["results"]
    return None


def _project(
    output: dict[str, Any],
    container: str,
    body: dict[str, Any] | None,
    results: list[Any],
    keep: int,
) -> dict[str, Any]:
    """``output`` with only its first ``keep`` results, and the arithmetic."""
    omitted = len(results) - keep
    if body is None:
        return {**output, container: results[:keep], "items_omitted": omitted}
    return {**output, container: {**body, "results": results[:keep], "items_omitted": omitted}}


def cap_output(output: Any, limit: int) -> tuple[Any, bool]:
    encoded = json.dumps(output, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) <= limit:
        return output, False
    # Shrink by dropping whole results before falling back to cutting text.
    # `normalized.output` is the receipt's `output`, so this is the last gate
    # before a tool result becomes both model-visible and citable, and the
    # preview envelope below destroys the shape both of those need: a body cut
    # mid-token parses as nothing and every `latest.output.<field>` path into
    # it goes dead — the dead-evidence failure `P2_EVIDENCE_PATH` and
    # `_unresolved_evidence_detail` exist to answer, arriving here instead by
    # way of a result that was merely large. Survivors stay whole and
    # unaltered, so what the model reads is a smaller true answer rather than
    # a prefix of a bigger one, and `items_omitted` states the loss as a number
    # instead of leaving `truncated` to be interpreted.
    projected = _results_container(output)
    if projected is not None:
        container, body, results = projected
        low, high = 0, len(results)
        while low < high:
            middle = (low + high + 1) // 2
            if _encoded_size(_project(output, container, body, results, middle)) <= limit:
                low = middle
            else:
                high = middle - 1
        # `low` is only ever assigned a width that measured within the limit,
        # so the projection is bounded whether or not size rises monotonically
        # with the item count. Zero means no single item fits: fall through.
        if low > 0:
            return _project(output, container, body, results, low), True
    # A normalized string envelope keeps arbitrary result shapes bounded and
    # leaves ample room for JSON escaping and gateway metadata.
    source = encoded.decode("utf-8", errors="ignore")
    target = max(0, limit - 128)
    low, high = 0, len(source)
    while low < high:
        middle = (low + high + 1) // 2
        candidate = {"preview": source[:middle]}
        if _encoded_size(candidate) <= target:
            low = middle
        else:
            high = middle - 1
    return {"preview": source[:low]}, True


def drop_redacted_results(output: Any, *, max_redactions: int) -> ResultsFilter:
    """Scrub a results[] body item by item, dropping only what fails closed.

    Each item is put through the same :func:`_scrub` the whole body gets, so
    one item's verdict is decided by the same rules as any other output. That
    is the point: this used to ask ``secrets.check``, which names both entropy
    families ``high_entropy`` and so cannot tell a hashed CDN asset path from a
    credential — the distinction `redact` draws and `_scrub` has weighed since
    2026-07-29. Asking the question that cannot express it dropped whole pages
    for one asset URL, and a provider returning a single result (a
    `get_contents` on one URL) had its entire call fail as a result.

    Only the URL-path family buys an item its life. An item whose every hit is
    a hashed path or an opaque query value is kept *redacted*, never whole. Any
    credential-family hit still drops the item entire, as does anything
    `_scrub` fails outright — this stays stricter than the whole-body policy,
    which would merely redact that credential in place, because a results[]
    body can afford to lose one item and keep the rest usable. Dropping is
    what keeps the gateway's empty-list hard fail reachable.
    """
    found = _results_container(output)
    if found is None:
        return ResultsFilter(output, 0, [], 0, [])
    container, body, results = found
    kept: list[Any] = []
    dropped_patterns: list[str] = []
    redacted_count = 0
    redacted_patterns: list[str] = []
    for item in results:
        scrubbed, failed, count, patterns = _scrub(item, max_redactions=max_redactions)
        evidence = [pattern for pattern in patterns if pattern != secrets.URL_PATH_ENTROPY]
        if failed or evidence:
            dropped_patterns.extend(evidence or patterns or ["unknown"])
            continue
        kept.append(scrubbed)
        redacted_count += count
        redacted_patterns.extend(patterns)
    if not dropped_patterns and not redacted_count:
        return ResultsFilter(output, 0, [], 0, [])
    # `redacted_results` sits beside the list it describes: at the top level
    # when the container *is* the list, inside the body when it wraps one.
    if body is None:
        filtered = {**output, container: kept}
        if dropped_patterns:
            filtered["redacted_results"] = len(dropped_patterns)
    else:
        replacement = {**body, "results": kept}
        if dropped_patterns:
            replacement["redacted_results"] = len(dropped_patterns)
        filtered = {**output, container: replacement}
    return ResultsFilter(
        filtered, len(dropped_patterns), dropped_patterns, redacted_count, redacted_patterns
    )


def redact_observation(value: Any) -> tuple[Any, int, list[str]]:
    if isinstance(value, str):
        result = secrets.redact(value)
        return result.value, result.count, list(result.patterns)
    if isinstance(value, list):
        output: list[Any] = []
        count = 0
        patterns: list[str] = []
        for item in value:
            clean, item_count, item_patterns = redact_observation(item)
            output.append(clean)
            count += item_count
            patterns.extend(item_patterns)
        return output, count, patterns
    if isinstance(value, dict):
        output: dict[Any, Any] = {}
        count = 0
        patterns: list[str] = []
        for key, item in value.items():
            clean_key, key_count, key_patterns = redact_observation(key)
            clean_item, item_count, item_patterns = redact_observation(item)
            output[clean_key] = clean_item
            count += key_count + item_count
            patterns.extend(key_patterns)
            patterns.extend(item_patterns)
        return output, count, patterns
    return value, 0, []


def _json_string_spans(value: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start: int | None = None
    escaped = False
    for index, character in enumerate(value):
        if start is None:
            if character == '"':
                start = index + 1
            continue
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == '"':
            spans.append((start, index))
            start = None
    return spans


def _redact_serialized_strings(value: str) -> tuple[str, int, list[str]]:
    redacted = value
    count = 0
    patterns: list[str] = []
    for start, end in reversed(_json_string_spans(value)):
        result = secrets.redact(value[start:end])
        if result.count:
            redacted = f"{redacted[:start]}{result.value}{redacted[end:]}"
            count += result.count
            patterns.extend(result.patterns)
    return redacted, count, patterns


def _serialized_secret(value: str) -> secrets.SecretMatch | None:
    for start, end in _json_string_spans(value):
        if match := secrets.check(value[start:end]):
            return match
    return None


def _scrub(output: Any, *, max_redactions: int) -> tuple[Any, bool, int, list[str]]:
    """Redact in place, then decide whether what is left is still returnable.

    Returns ``(output, secret_failed, count, patterns)``. The re-scan after the
    serialized pass is the backstop: a value only a serialized string boundary
    reveals must still fail the observation rather than reach the model.
    """
    redacted_output, count, patterns = redact_observation(output)
    serialized = json.dumps(redacted_output, ensure_ascii=False, default=str)
    serialized, serialized_count, serialized_patterns = _redact_serialized_strings(serialized)
    serialized_invalid = False
    if serialized_count:
        count += serialized_count
        patterns.extend(serialized_patterns)
        try:
            redacted_output = json.loads(serialized)
        except json.JSONDecodeError:
            serialized_invalid = True
        else:
            serialized = json.dumps(redacted_output, ensure_ascii=False, default=str)
    remaining = (
        secrets.SecretMatch(patterns[0]) if serialized_invalid else _serialized_secret(serialized)
    )
    # The density cutoff asks "is this output mostly secrets?", so it counts
    # only redactions that suggest one. Hashed segments in public URL paths are
    # redacted like any other hit but excluded from the tally: a real article
    # page carries dozens of hashed CDN assets, and counting them discarded
    # whole pages that held no secret (task_8d60dc18, 2026-07-29 — the agent
    # then answered from stale snippets and got the forecast wrong). The
    # re-scan backstop below is untouched and still fails the observation on
    # anything that survives redaction.
    dense = sum(1 for pattern in patterns if pattern != secrets.URL_PATH_ENTROPY)
    if dense > max_redactions or remaining is not None:
        pattern = (
            remaining.pattern if remaining is not None else patterns[0] if patterns else "unknown"
        )
        replacement: dict[str, Any] = {"redacted": True, "secret_pattern": pattern}
        if isinstance(redacted_output, dict) and isinstance(
            redacted_output.get("status_code"), int
        ):
            replacement["status_code"] = redacted_output["status_code"]
        return replacement, True, count, patterns
    return redacted_output, False, count, patterns


def normalize(
    output: Any,
    *,
    output_limit_bytes: int,
    max_redactions: int,
    external: bool,
) -> Normalized:
    """Redact, cap, and classify one raw tool output.

    ``output`` is consumed: an MCP envelope's ``_mcp_tool_error`` marker is
    removed here so it never reaches the model as part of the observation.
    """
    mcp_tool_failed = isinstance(output, dict) and output.pop("_mcp_tool_error", False) is True
    provider_failed = (
        external
        and isinstance(output, dict)
        and isinstance(output.get("status_code"), int)
        and output["status_code"] >= 300
    )
    secret_failed = isinstance(output, dict) and output.get("redacted") is True
    count = 0
    patterns: list[str] = []
    if not secret_failed:
        output, secret_failed, count, patterns = _scrub(output, max_redactions=max_redactions)
    output, truncated = cap_output(output, output_limit_bytes)
    failure_reason = (
        "mcp_tool_error"
        if mcp_tool_failed
        else "provider_http_error"
        if provider_failed
        else "secret_detected"
        if secret_failed
        else None
    )
    return Normalized(
        output=output,
        truncated=truncated,
        failure_reason=failure_reason,
        redaction_count=count,
        redaction_patterns=patterns,
    )
