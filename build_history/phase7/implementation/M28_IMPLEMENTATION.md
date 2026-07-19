# M28 Implementation: Pipeline and Containment

Date: 2026-07-19

## Built

- `harness.ingest.pipeline` reads items exclusively from a successful durable
  task-action receipt. It does not accept caller-supplied content. MCP actions
  match the attached server named by the active source; `web_fetch` actions
  match the exact operator-recorded URL.
- The agent loop invokes ingestion after a successful matching action only
  when `[ingest].enabled` is true. Ordinary and unmatched actions are unchanged.
- `harness.ingest.containment` applies a closed structured schema, verbatim-span
  and value-overlap checks, semantic/episodic-only type checks, external source
  enums, secret scanning, and the memory cap. Confidence never comes from the
  model; the store fixes it to `inferred`.
- `harness.store.ingest.commit_extraction` implements transaction contract 13.
  Item insertion/retry, contained memories, review rows, embed jobs, and the
  `ingest_extracted` event share one immediate SQLite transaction.
- Human contradictions are retained as parallel external memories with
  `injection_allowed=0` and a `contradiction` review. The human row remains
  current and is never superseded.
- Core candidates create `core_promotion` reviews. Consolidation reads only
  non-external memories, so external rows have no automatic core path.
- Raw items containing secrets are recorded as processed for one-shot dedup but
  create no memory and call no model; events contain only the detector pattern.
- Deleting an external memory atomically tombstones its ingest item. The same
  `(source_id, content_hash)` is skipped without a model call on replay.
- Item and new-memory caps bind every action receipt. Attachments, binary
  markers, and full-mail-body fields are rejected by the closed v1 item shape.

## Notable choices

`injection_allowed` is an explicit relational policy bit because the spec
requires contradictory external facts to exist for review while remaining
non-injected. The source table also makes `(transport, transport_ref)` unique,
so an action cannot ambiguously feed two purposes. Both choices implement
normative containment rather than expanding capability.

Pipeline errors after the external action receipt are audited as
`ingest_failed`; no external call is repeated. An unchanged item remains absent
or unextracted and is retried whole on the next operator-ratified poll.

No new dependency or stop-line amendment was introduced.
