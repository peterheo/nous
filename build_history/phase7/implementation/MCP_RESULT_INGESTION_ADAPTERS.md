# MCP Result Ingestion Adapters

- **Date:** 2026-07-22
- **Scope:** Phase 7 compatibility and source-scope hardening
- **Phase 8:** not started; its entry gate remains unchanged

## Outcome

The attached Exa `get_contents` and Firecrawl `scrape` tools can now feed the
existing Phase 7 ingestion pipeline through bounded deterministic projections.
Every MCP ingestion source records an exact discovered-tool allowlist; another
tool on the same server cannot become a source action.

Both document bridges now mirror their bounded text result into MCP
`structuredContent`. This is a security boundary, not just a convenience: the
gateway can scan and redact individual fields while preserving valid JSON,
instead of treating a serialized document as one opaque high-entropy string.

The adapters preserve the durable action receipt as authority, require a stable
public URL, cap projected title/content to one 12,000-character excerpt, use
action completion as observation time, and fix eligible model candidates to
`external_document`. Native `items`
sources remain compatible. Search, Calendar, status, unknown, malformed,
truncated, and reference-less results fail closed.

The operator later ratified two additional result classes. Exact adapters now
project Exa/Firecrawl `search` rows only when they carry stable public URLs, and
Google Calendar `list_events` rows only when they carry stable event IDs.
Search candidates remain `external_document`; listed events are fixed to
`external_calendar`. Calendar writes and `get_event` stay excluded from this
pipeline because their verified artifact-memory path remains authoritative.
An audited operator API/CLI operation atomically replaces an existing MCP
source's tool allowlist and, when supplied, its purpose.

## Containment

No new fetch path or model call was added. Existing item secret checks,
content-hash deduplication, source-span verification, inferred-confidence
ceiling, external-over-human refusal, review parking, caps, labeled retrieval,
and deletion tombstones remain downstream of normalization unchanged.

## Verification

Acceptance covers both live result shapes, exact-tool matching, missing or
invalid tool scopes, malformed/oversized receipts, missing references,
unsupported tool refusal, and deterministic source-type enforcement. Exact
commands and live deployment evidence are recorded in the verification report
created during rollout.
