# M33 Verification

Date: 2026-07-24

## Acceptance coverage

Thirty-eight M33 tests prove:

- partition assignment is deterministic-first (operator session context wins,
  model enum fills the residue, absence/unknown/disabled resolve to the
  configured default) and the extraction schema gains exactly one enum field
  only while the lifecycle is enabled;
- retrieval, `select_injected`, core eligibility, core serving, and an
  end-to-end `/chat` round trip all return one partition and nothing from the
  other — neither retrieved rows nor the core block cross the boundary;
- the adversarial suite: message content, retrieved memory content, model
  extraction output, and a tool-execution context each attempt a partition
  switch and each fail, with the session's context provably unmoved (the
  model may still label a *memory's own* partition, which is what §6.4
  permits);
- operator reassignment round-trips through the CLI for both memories and
  sessions with `memory_partition_set` / `session_partition_set` audit events
  carrying ids and labels only, tool-execution contexts refused 403, and
  unknown partitions refused 422;
- cross-partition listing is available only on the operator surface;
- the disabled-golden suite: shipped rows and sessions carry only default
  partitions, retrieval with an explicit default partition equals the
  baseline call, consolidation and core serving are unchanged, and no
  assembled context mentions partitions;
- the posture generator measures expiry counts, partition counts, digest
  latency, cross-partition leaks, and lifecycle deletions, passes on the
  dormant store, and fails when a deletion rides a lifecycle trace.

## Results

- `pytest -q`: 566 passed, 2 live tests deselected.
- `ruff check .`: all checks passed.
- `ruff format --check .`: 199 files already formatted.
- `PHASE8_GATES.md`: PASS — 0 cross-partition leaks, 0 automatic deletions
  for a lifecycle reason, 6 partition scenarios exercised, expiry counts and
  digest latency reported.

## RISKS.md review (full, at the phase gate)

Every row in `docs/project/RISKS.md` was reviewed:

- **Phase 8 built ahead of its evidence gate (accepted 2026-07-24).**
  Unchanged and still binding. All thresholds remain provisional placeholders;
  the feature ships dormant and the re-measurement duty attaches to any
  `[lifecycle].enabled = true`. No Phase 8 code path activates while the
  switch is false (asserted by the M31, M32, and M33 golden suites).
- **Wrong-expiry utility loss.** Mitigations are now built, not just specced:
  expiry is a reversible status flip, stale rows stay queryable, the expiry
  report ships, and the gate reports counts by class and status. Nothing is
  deleted anywhere; the gate now measures that claim directly.
- **Partition misassignment.** Mitigations built: conservative default,
  operator-only context and correction with audit events, adversarial suite
  green, and cross-partition leaks measured as a gate-failing metric. New
  residual recorded at M33: supersession still matches on `subject_key`
  alone, so a same-subject write from another partition closes the earlier
  row — counted by the gate's cross-partition supersession scan rather than
  prevented, because the supersession contract is inviolable.
- **Digest fatigue.** Mitigations built: `digest_max_items` caps an open
  digest, delivery is pull-only, and the gate reports open digests,
  unresolved items, and oldest-open latency so a backlog cannot accumulate
  invisibly between gates.
- **All prior-phase rows** (Phases 1–7: MCP poisoning and drift, stdio
  sandboxing, mutable host partition, calendar injection and OAuth scope,
  Firecrawl isolation, durable prompt injection, corpus skew, sensitivity
  aggregation and its local-only backup posture, unattended execution,
  schedule-store origination, ntfy.sh transit, ID collision, and the
  mitigated/retired rows) were reviewed with no change in status. Phase 8
  adds no external egress, no new autonomous loop, and no new dependency, so
  none of their acceptance conditions moved.

The Phase 4 §7 sophistication ledger was reviewed. No trigger crossed its
activation threshold; no Part II item was activated.
