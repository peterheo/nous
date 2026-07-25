# M33 — Partitions, scenarios, posture

- **Date:** 2026-07-24
- **Spec:** `BUILD_SPEC_PHASE8.md` §5, §6.4, §8 (M33), §9
- **Tests first:** `tests/m33/` (38 tests) were written before the source
  change, then the implementation was built to green them plus the full
  offline suite.

## What was built

### Where a partition lives

Memory rows already carried `partition` from migration 0009. M33 adds
migration **0011** for the two surfaces that carry partition *context*
rather than partition *membership*:

- `sessions.partition` — the operator-declared context of a conversation.
- `core_memory.partition` — core blocks are partitioned exactly like the
  memories they summarize (§6.4).

Both default to `personal` with a CHECK constraint, so the migration is a
no-op for every existing row.

### Assignment (§6.4, §0.3 call 2)

`lifecycle.assign_partition` is deterministic-first, in the same shape as
M31's validity assignment:

1. An operator-declared session partition (one differing from
   `partition_default`, i.e. explicitly set) wins outright — the model may
   not overrule the operator's declared context.
2. Otherwise the model's one added enum field decides.
3. An absent, unknown, or lifecycle-disabled value resolves to
   `partition_default`. A wrongly-default memory is visible and correctable;
   a wrongly-partitioned one is invisible where it belongs.

The extraction schema gains exactly one field (`partition`, enum
`personal|work`) and one guidance paragraph, both only while
`[lifecycle].enabled`. With the switch off the schema, prompt, and messages
stay byte-identical to the pre-Phase-8 surface.

### Isolation

- **Retrieval:** `select_injected` drops rows outside the active partition
  and `search` takes the partition through, defaulting to `personal`.
- **Context assembly:** `/chat` scopes both the core block and the retrieval
  call to `session.partition`; the agent paths (`plan.produce`,
  the decision loop, `retrieve_for_task`) scope to the originating session's
  partition through `sessions.partition_of`.
- **Core memory:** `core.served/pending/write/user_edit/approve` and
  `memories.list_core_eligible` are partition-scoped; consolidation builds
  one block per partition, and the worker iterates partitions only while the
  lifecycle is enabled (one rebuild, exactly as before, while dormant).
  Versions stay globally monotonic; only serving is scoped.
- **Deletion:** the core scrub inside the deletion contract scrubs the
  deleted row's own partition block — the only block that can contain lines
  derived from it. The contract itself is untouched.

### Operator surfaces (§9)

- `POST /memory/{id}/partition` and `POST /session/{id}/partition`, both
  rejecting a tool-execution context (403) and both emitting audit events
  (`memory_partition_set`, `session_partition_set`) with id-and-label-only
  payloads.
- `python -m harness.cli.lifecycle set-partition|session-partition`.
- `python -m harness.cli.chat --partition work` — the flag rides the chat
  request envelope (`ChatRequest.partition`), never message content, and is
  refused from a tool-execution context.
- `GET /memory` remains the one cross-partition view (§6.4's "cross-partition
  retrieval requires the operator surface") and gains an optional
  `?partition=` filter.

### Posture (`harness/eval/lifecycle_gates.py`)

Generates `docs/gates/PHASE8_GATES.md` from offline scenario measurements
(`tests/fixtures/phase8_scenarios.jsonl`) plus a store scan reporting:
expiry counts by class and status, current memories by partition, digest
review latency (open digests, unresolved items, oldest open digest), and two
hard zeros — cross-partition leaks (scenario-measured injections plus
cross-partition supersessions found in the store) and automatic deletions for
a lifecycle reason (any `memory_deleted` event sharing a trace with any
Phase 8 event). The gate fails if either is non-zero or if no partition
scenario was exercised; a test proves the failing direction by deleting a
memory inside a sweep's trace.

## Deviations recorded

1. `session_partition_set` is one event type beyond §5's list, so a session
   context change is audited distinctly from a memory's reassignment.
2. Partition is not part of supersession matching. The supersession contract
   is inviolable and matches on `subject_key` alone; a same-subject write
   from another partition therefore still closes the earlier row. The gate
   counts exactly this as a cross-partition leak so it cannot happen quietly.
3. The partition filters (retrieval, core eligibility, core serving) are
   unconditional rather than gated on `[lifecycle].enabled`, following M31
   deviation 3: rows and sessions leave the default only by an explicit
   operator action or the enabled-gated control call, so the filters are
   provably inert while dormant (golden tests), and an operator's partition
   decision keeps holding if the switch is later turned off.
4. External ingested memories are written at the default partition; Phase 7
   sources carry no partition of their own in v1. Promotion of an external
   memory to a human fact preserves the row's partition rather than
   resetting it.

## Verification

See `build_history/phase8/verification/M33_VERIFICATION.md`. The posture
report was generated against a freshly migrated store: the feature is dormant
and no shipped row carries a non-default value, so every store-scanned metric
is structurally zero or empty.
