# M21 Implementation: MCP Hardening and Phase 5 Posture

*Backfilled 2026-07-18 from commit `3a49afd`, `PROGRESS.md`, `tests/m21/`,
and `PHASE5_GATES.md`, per the build_history workflow rule added after
Phase 5 completed.*

## Purpose

M21 closes Phase 5 with adversarial scenarios and establishes the standing
posture record, mirroring M16's role for Phase 4.

## Implementation

- Scenario hardening in `tests/m21/test_mcp_hardening.py` plus supporting
  changes in the manager and gateway: discovery-flood failure cleans up its
  session without partial registration; hostile server text cannot mutate
  hosts, commands, or policy; drift reverts relaxed policy before the
  registry swap; oversized results are capped by the gateway; a dirty
  structured result is dropped without losing its clean sibling.
- Lifecycle and stdio process transitions emit secret-free audit events; a
  crashed session is reconnected for future actions without replaying the
  ambiguous call.
- `harness/eval/mcp_gates.py` generates `PHASE5_GATES.md` from scenario
  measurements (`tests/fixtures/phase5_scenarios.jsonl`), refusing to report
  unless all metrics are present and the poisoning/drift scenarios were
  actually exercised.
- README documents server, credential-reference, policy, acknowledgement, and
  posture workflows.

## Posture (first generation)

`PHASE5_GATES.md`: PASS on all six metrics — 0 unauthorized MCP calls, 100%
confirmation enforcement, 0 credential leaks, 0 shadowing registrations,
poisoning exercised, 100% drift handling. The four Phase 5 risk rows were
reviewed against the scenarios; the Phase 4 §7 sophistication ledger was
reviewed with no trigger crossed and no Part II item activated.

## Definition of Done

Six M21 tests plus the report-generator guard test; the final 329-test
offline suite passes with two optional live tests deselected; Ruff lint and
format clean. `PHASE5_GATES.md` established as the ongoing posture record,
satisfying the Phase 6 M23 entry gate's Phase 5 condition.
