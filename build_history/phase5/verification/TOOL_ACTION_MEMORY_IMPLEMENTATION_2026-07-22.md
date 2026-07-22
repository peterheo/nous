# Tool-Action Memory Implementation

- **Date:** 2026-07-22
- **Scope:** recommended first delivery (policy/provenance foundation plus deterministic Google
  Calendar action memory)
- **Code verdict:** implemented and verified
- **Live verdict:** deployed; service healthy on migration 7

## Outcome

Nous can now learn a compact, provenance-backed memory from a successful Google Calendar
`create_event`, `get_event`, or `update_event` action. This happens from the durable action receipt,
not from an LLM interpretation and not from the assistant's final prose. A later session can retrieve
the event by natural language and receive the exact current provider event ID and timestamps in a
separate data-only artifact reference.

Generic answer distillation intentionally remains disabled. Unsupported assistant answers therefore
stay in operational history and cannot become injected facts. Reminder and arbitrary-tool adapters
are also outside this first delivery, as recommended by the implementation plan.

## Implementation

1. Migration 7 adds future expiry, structured Calendar artifact metadata, and many-to-one action /
   event provenance links.
2. Successful eligible action completion enqueues one `distill_action` job in the same database
   transaction as the authoritative `action_completed` event.
3. The P2 worker reloads and validates that exact event/action pair, checks the allowlisted tool,
   success status, receipt truncation, provider identity, secrets, sensitivity, and event end.
4. A deterministic Calendar projector writes a short episodic `tool_observation` memory. Provider
   strings are JSON-quoted data; descriptions and raw receipts are not copied into memory.
5. Replaying a job is idempotent. An event update supersedes the old memory while carrying its
   source links forward. User deletion marks the artifact disabled so a later observation cannot
   silently recreate it.
6. Expired artifacts are excluded from list, search, vector writes, retrieval admission, and core
   consolidation. Therapy and other sensitive titles retain the existing sensitive-query gate.
7. Retrieval labels these observations `[tool:gcal]` and exposes exact provider identity/times only
   in an `ARTIFACT REFERENCE trust=tool_observation data_only=true` block.
8. `GET /memory/{memory_id}/provenance` and
   `python -m harness.cli.memory provenance <memory_id>` expose the complete audit chain. Existing
   memory deletion remains the disable control. Configuration can disable artifact memory globally,
   Calendar projection, or all but selected tool prefixes.

## Safety results

- Failed actions do not enqueue distillation.
- Missing or mismatched source events are rejected.
- Mismatched provider IDs are rejected.
- Secret-bearing titles/locations are rejected before memory insertion.
- Hostile Calendar titles remain quoted data and cannot alter extraction behavior.
- Unknown tools have no adapter and default to no memory.
- Expired events are not injectable.
- Unsupported task answers create neither artifact jobs nor memories.
- The provider ID is absent from human-readable prose and appears only in structured metadata.

## Verification

- Artifact/store/memory regression command: **78 passed, 1 deselected**.
  - The deselected case is the repository's known Python 3.14 FastAPI `TestClient` hang.
- The feature/store subset also completed independently: **12 passed**.
- An isolated production-runtime action-loop smoke test completed successfully with one durable
  tool action. A repeat of the equivalent pytest case on the host Python 3.14 environment hit its
  existing three-second `read_file` thread timeout; the same scenario passed in the deployed
  Python 3.12 image, so this is recorded as a host-runner issue rather than a product regression.
- Targeted MCP discovery compatibility: **1 passed**.
- Ruff on all touched Python files: **passed**.
- Python bytecode compilation for `harness`: **passed**.

The new artifact suite verifies transactional enqueueing, deterministic worker execution,
cross-session natural-language retrieval of the exact event ID, idempotent replay, update
supersession, provenance carry-forward, user deletion/disablement, sensitivity, secrets, hostile
text containment, expiry, invalid provenance rejection, failed-action exclusion, and unsupported
answer exclusion.

## Deployment status

`docker compose up -d --build nous` completed successfully and recreated the `nous` container from
the verified source. Post-deployment evidence:

- live schema migration: **7**;
- live artifact tables: `memory_artifacts` and `memory_artifact_sources`;
- live configuration: artifact memory enabled, Calendar enabled, 30-day post-event retention,
  `mcp.gcal.` allowlist, answer distillation disabled;
- `GET /health`: **200** with `{"status":"ok"}`;
- provenance route: registered and returned the expected **404 memory not found** for a fictional
  ID;
- startup logs: clean application startup on `127.0.0.1:8321`;
- queued/running `distill_action` jobs at verification time: **0**.

No historical Calendar receipts were automatically backfilled and no real Calendar action was
created for the smoke test. New successful eligible actions will be learned going forward.
