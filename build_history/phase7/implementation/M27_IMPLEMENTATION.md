# M27 Implementation: Sources, Items, and Provenance Schema

Date: 2026-07-19

## Built

- Migration `0006_ingest.sql` adds `ingest_sources`, `ingest_items`, and
  `memory_review`, then rebuilds `memories` without changing rowids so the FTS
  external-content table remains coherent.
- External source types are `external_document`, `external_feed`, and
  `external_calendar`. The schema itself requires an `ingest_item_id` and
  `confidence='inferred'`; non-external rows are forbidden from carrying an
  ingestion item.
- `harness.store.ingest` owns all source/item/review SQL. Source mutations and
  audit events share one immediate transaction, with an injected crash seam
  proving rollback.
- Content hashes are lowercase SHA-256 and unique per source. `tombstoned_at`
  lands on `ingest_items` now because Phase 7 §5.6 requires the item-layer
  resurrection block in M28; it is dormant in M27.
- The authenticated operator API and `harness.cli.ingest` manage sources. A
  source may reference only an already-attached MCP server or an exact
  allowlisted HTTPS `web_fetch` host. Internal tool-execution context is
  rejected before every route.
- `IngestSettings` ships disabled with the normative caps and default
  sensitivity. `config.toml` contains the explicit dormant section.

## Notable choices

The existing relational memory schema had no generic JSON provenance object,
so the normative item chain is represented as a nullable foreign key rather
than an opaque JSON field. This strengthens the spec: SQLite enforces the
external/non-external provenance partition and the item must exist. Existing
memory rowids are preserved during migration so FTS and vector IDs remain
stable.

No dependency or prior stop line changed.
