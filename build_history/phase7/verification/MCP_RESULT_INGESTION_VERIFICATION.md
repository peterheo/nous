# MCP Result Ingestion Verification

Date: 2026-07-22

## Acceptance coverage

The compatibility hardening proves:

- migration 0008 records a non-empty exact discovered-tool allowlist for MCP
  sources while web-fetch sources retain an empty MCP tool list;
- source API and CLI creation and updates reject missing, malformed, and
  undiscovered tool scopes, while successful scope updates are atomic and
  audited;
- only an enabled source's exact server and tool pair can trigger ingestion;
- Exa and Firecrawl `search` project bounded public result metadata, while Exa
  `get_contents` and Firecrawl `scrape` project bounded public documents; all
  four require stable URLs and deterministic `external_document` provenance;
- Google Calendar `list_events` projects bounded event metadata with stable
  `gcal:event:<id>` references and deterministic `external_calendar`
  provenance;
- private/localhost URLs, malformed or oversized receipts, missing references,
  Calendar rows without a stable event ID, status output, unknown tools, and
  all non-allowlisted Calendar reads and writes fail closed;
- adapter-selected source type is enforced before any memory write;
- document bridges provide bounded `structuredContent`, allowing field-level
  secret handling without corrupting an opaque serialized JSON receipt;
- native MCP `items` sources and all existing deduplication, containment,
  contradiction, review, trust, retrieval, and tombstone behavior remain
  compatible.

## Automated results

- Original targeted Phase 7 suite: 34 passed, 4 integration cases deselected because the
  host Python 3.14 TestClient/tool-thread combination hangs.
- Search and Calendar follow-up suite: 31 passed, 4 integration cases
  deselected for the same host-only TestClient hang.
- Adapter acceptance after the follow-up: 9 passed.
- Complete Exa/Firecrawl bridge suite: 13 passed outside the socket-restricted
  sandbox.
- Final affected suite in the owning Python 3.12 runtime: 55 passed.
- Full offline suite in the owning Python 3.12 runtime: 464 passed, 2 live
  tests deselected.
- Repository-wide Ruff lint and format checks: passed. One pre-existing
  wrapping-only format drift in `harness/eval/gates.py` was normalized.
- `python -m compileall -q harness`: passed.
- `git diff --check`: passed.

## Live rollout

- Rebuilt and restarted `nous-harness:latest`.
- Service health returned HTTP 200.
- Schema versions are 1 through 8, and `ingest_sources.tool_allowlist` exists.
- Missing tool scope and an undiscovered tool both returned HTTP 422.
- Registered source `ingsrc_ec1f88a0` (`exa-documents`) with the sole allowed
  tool `get_contents`; `search` remains excluded.
- First public SQLite WAL fetch completed exactly once. Its pre-fix opaque MCP
  text receipt was safely refused after gateway redaction made the inner JSON
  malformed, producing zero items and zero memories. That observation exposed
  and motivated the `structuredContent` repair.
- An action-free task stalled while the local generation server was
  unresponsive and was cancelled before retry; it could not duplicate a tool
  effect.
- Post-repair task `task_9c9de7d6` called only `mcp.exa.get_contents` with the
  exact SQLite URL. Receipt `action_3136c586` persisted a valid structured row
  with a public URL and bounded text.
- Live extraction exposed two further fail-closed mismatches: unbounded model
  candidates could exceed the response budget, and the prompt did not state
  containment's lowercase-key/contiguous-span rules. The final contract limits
  input to a 12,000-character excerpt, output to three bounded candidates, and
  encodes both rules in schema plus prompt.
- The only intermediate ingest item had zero linked memories and was deleted
  explicitly before the corrected retry; the durable source action remained.
- Final retry recorded item `ingitem_a7e47d4f` and three inferred
  `external_document` memories with exact item provenance. The atomic event
  reports `memory_count=3`; rejected candidates, contradictions, reviews, and
  secret rejections were all zero.
- Replaying the same durable receipt returned `duplicates=1` and wrote zero
  new memories, proving content-hash deduplication live.

This rollout is Phase 7 hardening only. It does not begin Phase 8 or satisfy its
operational entry gate.

## Search and Calendar follow-up rollout

- Rebuilt and restarted `nous-harness:latest`; health returned HTTP 200.
- Before changing live state, an attempted Exa scope update with an
  undiscovered tool returned HTTP 422 and made no change.
- Updated `ingsrc_ec1f88a0` (`exa-documents`) atomically from
  `get_contents` to `search,get_contents`, and revised its purpose to cover
  both public search metadata and fetched documents. Event
  `ingest_source_tools_updated` records the old and new tool lists and purpose.
- Created `ingsrc_bf54ae9c` (`calendar-events`) with personal sensitivity and
  the sole allowed tool `list_events`. Calendar `get_event` and every write
  tool remain outside this ingestion source.
- The deployed adapters normalized an existing successful Exa search receipt
  into three bounded `external_document` items and an existing successful
  Calendar list receipt into three bounded `external_calendar` items. No event
  content was printed during verification.
- Full contained extraction recorded all six items. The Exa search receipt
  wrote four new document memories; the Calendar receipt wrote eight new
  calendar memories. There were no contradictions, reviews, secret
  rejections, invalid items, or rejected candidates.
- Replaying each durable receipt returned `duplicates=3` and wrote zero new
  memories, proving live content-hash deduplication for both adapters.
