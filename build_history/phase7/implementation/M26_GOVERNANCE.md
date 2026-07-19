# M26 Governance: Passive Ingestion Ratified, Nothing Built

Date: 2026-07-19

## Authority decision

The project owner explicitly ratified `DESIGN_PHASE7_INGESTION.md` as the
normative Phase 7 specification and explicitly renewed acceptance of MCP
tool-description poisoning and behavioral drift for the new durable-memory
write path. The owner also accepted durable prompt injection, quiet corpus
skew, and sensitivity aggregation as Phase 7 residual risks.

## What was recorded

- `BUILD_SPEC_PHASE7.md`, promoted as the normative M26–M29 specification.
- A `DECISIONS.md` entry recording the product goal, the declined chat-only
  alternative, zero stop-line amendments, and no new dependencies.
- Three `RISKS.md` rows plus renewed evidence on the two applicable Phase 5
  rows. The durability review found backup posture operationally incomplete,
  so the sensitivity row requires evidence or a deliberate exception before
  the first production source is enabled.
- `CLAUDE.md` authority, workflow, and hard-rule amendments.
- The one-paragraph `PROGRESS.md` milestone record.

## Entry-gate review

- Phase 5 is complete through M21 and `PHASE5_GATES.md` reports PASS.
- Phase 6 read-and-report machinery is complete through M24; Phase 6 is fully
  complete through M25 and `PHASE6_GATES.md` reports PASS.
- The Phase 4 §7 ledger remains untouched. Phase 7 amends zero prior stop
  lines.
- `[ingest].enabled` remains specified false with zero shipped source rows.

## Definition of done

M26 changes governance records only. No runtime source, schema, dependency, or
production configuration is changed. With this record complete, M27 may begin
test-first under `BUILD_SPEC_PHASE7.md` §0.

## Verification

The full offline suite was run in the project's Python 3.12 container because
the host's newly installed Python 3.14.4 hangs while shutting down an unchanged
`asyncio.to_thread` executor. Container verification is green: 370 passed,
2 live tests deselected. `ruff check .` reports all checks passed.
