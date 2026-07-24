# BUILD_SPEC_PHASE8 — Memory Lifecycle (v1)

**STATUS: RATIFIED 2026-07-24 BY OPERATOR WAIVER.** Written 2026-07-19
as forward planning at the operator's request, ahead of the evidence its
entry gate requires. On 2026-07-24 the operator directed implementation
to begin immediately, waiving the unmet §0 entry-gate items rather than
satisfying them; the recorded governance change is the `DECISIONS.md`
entry of that date (the M17 pattern), together with the `CLAUDE.md`
authority-order and workflow amendments and this renaming. Because the
gate's evidence did not exist at ratification, every numeric threshold
below remains a **provisional placeholder**, adopted as the shipped
default only. Binding consequence of the waiver: before
`[lifecycle].enabled` is ever set `true`, the waived evidence MUST be
re-measured and every provisional threshold confirmed or replaced
against the then-real corpus, recorded in `DECISIONS.md`.

Revised 2026-07-20 for local-model discipline (§0.3): every
model-dependent contract now names its call, its deterministic
precursor, and its conservative fallback; nothing assumes a model
upgrade.

Scope: the lifecycle of durable memory — temporal validity, staleness-
aware ranking, contradiction review, and sensitivity partitions. This is
the phase v6 §16 records as anticipated design intent. It amends **zero
stop lines** (§0.2).

Requirement keywords as in `BUILD_SPEC.md`: MUST / MUST NOT binding;
SHOULD deviations need a `DECISIONS.md` note.

---

## 0. Entry Gate, Provenance, and Ground Rules

**Entry gate (MUST).** Implementation (M31) MUST NOT begin until:

1. The full prior suite and every posture report (PHASE2–7 gates) are
   green, and all `RISKS.md` rows have been reviewed at this gate.
2. `[ingest].enabled` has been `true` in production for ≥ 28 days
   (placeholder) and the store holds ≥ 100 external-provenance memories
   (placeholder) — lifecycle problems must exist before lifecycle
   machinery does.
3. The evidence memo exists: measured counts of (a) memories whose
   content is demonstrably time-bounded, (b) at least one real
   contradiction observed between an external memory and a human fact
   or between two external memories, recorded with row ids.
4. The M30 governance record is complete and the operator has
   re-ratified this document against the evidence memo.

**Entry-gate disposition (2026-07-24).** Item 1: full offline suite and
lint re-run green at ratification; posture reports are historical PASS
records, not freshly regenerated (Phase 7's predates live ingestion) —
waived as fresh entry measurements, with regeneration owed at the next
version-update ceremony. Items 2–3: unmet in fact (2 days of ingest
tenure, 15/100 external memories; the rescheduled-Calendar pair of the
evidence memo is accepted as the real contradiction per that memo's
recommendation) — waived by recorded operator decision. Item 4:
performed against partial evidence; all placeholders provisional per
the STATUS block. The re-validation duty moves to the
`[lifecycle].enabled` enablement boundary and is binding.

**Provenance.** Like Phases 5–7, this is an owner-authority adoption,
not a §7 activation; the Phase 4 Part II ledger and its protocol are
untouched (§7). Unlike Phases 5–7, this spec was drafted before its
evidence existed — that is exactly why gate items 2–3 are load-bearing
and why re-ratification is mandatory, not ceremonial.

**Ground rules.** `BUILD_SPEC.md` §0 applies unchanged. No new
dependency. Landing is dormant: `[lifecycle].enabled = false` and no
shipped row carries a validity or partition value other than the
defaults.

### 0.1 What survives unchanged (MUST)

- The three inviolable transaction contracts (turn commit, supersession,
  deletion) and all contracts added since. Expiry is not deletion and
  MUST NOT touch the deletion contract's path.
- The trust hierarchy: human-stated facts outrank external memory;
  nothing in this phase creates an automatic path for external content
  over human facts or into core memory.
- Retrieval architecture (FTS + vector + RRF + relevance judge); this
  phase modulates ranking inputs, it does not replace the pipeline.
- The secrets detector's dispositions at every sink.

### 0.2 Stop-line amendments (exhaustive)

None. Phase 8 amends no stop line of any prior spec. Every prior bullet
remains in force verbatim.

### 0.3 Local-model discipline (MUST)

The resident model is a local llama.cpp model on consumer hardware —
the project's founding constraint. This phase MUST NOT require, assume,
or silently degrade without a larger model, a second model, or
non-local inference. New resident-model calls are enumerated here
exhaustively; each is schema-constrained with a small output, preceded
by a deterministic path, and fails toward the conservative default:

1. **Validity class** (§6.1): one enum field added to existing
   extraction calls; rules run first, the model decides only the
   ambiguous residue, uncertainty resolves to `durable`.
2. **Partition** (§6.4): one enum field on the same call; uncertainty
   resolves to the configured default.
3. **Contradiction confirmation** (§6.3): a binary judgment over
   exactly one deterministically-generated candidate pair per call
   (the relevance-judge pattern); the model never scans the store.

Staleness ranking, expiry sweeps, and digest assembly are arithmetic
and templates — zero model calls.

---

## 1. What Is Being Built

Four capabilities over the existing memory store:

1. **Temporal validity** — memories carry validity metadata; expiry
   transitions them out of default retrieval without deleting them.
2. **Staleness-aware ranking** — retrieval scoring and the relevance
   judge become age- and validity-aware.
3. **Contradiction review digests** — detected contradictions accumulate
   into operator-reviewed digests; resolution happens only through the
   existing supersession/deletion contracts, only by operator action.
4. **Sensitivity partitions** — `work` / `personal` partition labels
   with retrieval isolation.

---

## 2. Pinned Stack

No addition to the dependency allowlist. All schema work rides the
existing migration runner; all ranking work is arithmetic over existing
retrieval outputs; digest review is CLI + local API.

---

## 3. Repository Layout (additions only)

```text
harness/
  memory/
    lifecycle.py      # validity transitions, staleness scoring
    contradiction.py  # detection + digest assembly
  store/
    migrations/000N_lifecycle.sql   # N = next number at build time
  cli/
    lifecycle.py      # digest review, partition assignment, expiry report
tests/
  m31/ ... m33/
```

---

## 4. Configuration (additions to `config.toml`)

```toml
[lifecycle]
enabled = false               # master switch; false = no transitions,
                              # no digests, ranking unchanged
default_validity_class = "durable"   # durable | seasonal | volatile
volatile_horizon_days = 30           # placeholder
seasonal_horizon_days = 180          # placeholder
staleness_halflife_days = 90         # placeholder ranking decay
digest_max_items = 20
partition_default = "personal"
```

---

## 5. Database Schema (migration 000N)

Additive columns on the memory table (names final at build time against
the real schema): `validity_class TEXT NOT NULL DEFAULT 'durable'`,
`valid_until TEXT` (nullable), `lifecycle_status TEXT NOT NULL DEFAULT
'active' CHECK (lifecycle_status IN ('active','stale','archived'))`,
`partition TEXT NOT NULL DEFAULT 'personal' CHECK (partition IN
('personal','work'))`.

New table:

```sql
CREATE TABLE contradiction_digests (
  digest_id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('open','reviewed')),
  reviewed_at TEXT
);
CREATE TABLE contradiction_items (
  digest_id TEXT NOT NULL REFERENCES contradiction_digests(digest_id),
  memory_id_a TEXT NOT NULL,
  memory_id_b TEXT NOT NULL,
  detected_at TEXT NOT NULL,
  resolution TEXT,   -- NULL | 'superseded_a' | 'superseded_b' | 'kept_both'
  PRIMARY KEY (digest_id, memory_id_a, memory_id_b)
);
```

New event types: `memory_expired`, `memory_marked_stale`,
`memory_partition_set`, `contradiction_detected`,
`contradiction_digest_opened`, `contradiction_resolved`. Payloads carry
ids, classes, and counts — never memory content.

### 5.1 Transaction Contracts (MUST)

- **Expiry transition:** the `lifecycle_status` change and its event
  commit in one transaction. Expiry MUST NOT delete, rewrite content,
  or touch embeddings; it is a status flip only, reversible by operator
  CLI.
- **Resolution:** an operator resolution applies through the existing
  supersession or deletion contract unchanged, plus the
  `contradiction_resolved` event, in one transaction. There is no third
  mutation path.

---

## 6. Behavioral Contracts

### 6.1 Temporal validity

Validity is assigned rules-first: explicit dates and duration phrases
in the source text set `validity_class` and `valid_until`
deterministically; only the ambiguous residue goes to the resident
model as one added enum field on the existing schema-constrained
control calls (never parsed from free text), and uncertainty resolves
to `durable` — a wrongly-durable memory costs a later review, a
wrongly-volatile one silently loses a fact. A user-stated date always
wins over any computed horizon. A sweep
(existing job machinery, no new scheduler) transitions past-`valid_until`
rows `active → stale`. `stale` rows are excluded from default retrieval
and from context injection; they remain queryable by explicit operator
CLI and are never auto-deleted. `archived` is operator-only.

### 6.2 Staleness-aware ranking

For `active` rows, retrieval fusion gains a multiplicative recency
factor with `staleness_halflife_days` per validity class; the relevance
judge prompt gains the memory's age and class as structured fields.
Human-stated facts never decay below external memories of equal age
(trust hierarchy preserved in the arithmetic, asserted by test).

### 6.3 Contradiction digests

Detection runs inside existing consolidation and ingestion containment
passes (no new autonomous loop) and is deterministic-first: candidate
pairs come from the same-subject and slot-conflict signals the
supersession machinery already computes — the model never free-scans
the store. Each candidate pair then gets one binary schema-constrained
confirmation call (the relevance-judge pattern: two memories in,
contradiction yes/no out); confirmed pairs are recorded, batched into
an open digest, capped at `digest_max_items`. Digests are surfaced
only on the operator CLI/API — never injected into model context, never
push-notified in this phase (that is Phase 11 scope). Resolution
options are exactly the three in §5; the digest MAY carry a
model-suggested resolution as one of those three enum values (no
prose), and that suggestion carries no authority and triggers nothing.

### 6.4 Sensitivity partitions

Every memory carries a partition. Sessions carry a partition context
(default `personal`, set only by the operator surface or CLI flag —
never by model output or retrieved content). Retrieval and context
assembly filter to the active partition; core memory blocks are
partitioned the same way. Cross-partition retrieval requires the
operator surface. Extraction assigns partitions via the schema-
constrained control call with the conservative default; misassignment
is corrected by operator CLI only.

---

## 7. Relation to the Phase 4 Part II Ledger

Untouched. If lifecycle telemetry ever evidences a ledger item, that
item still goes through §7.1 of `BUILD_SPEC_PHASE4.md`.

---

## 8. Milestones and Acceptance Criteria

### M30 — Governance (no code)
This file re-ratified against the evidence memo; `DECISIONS.md` entry;
`RISKS.md` rows (wrong-expiry utility loss, partition misassignment,
digest fatigue); `CLAUDE.md` amendments; `PROGRESS.md` paragraph.
Done when: documents merged; suite and lint green; no source change.

### M31 — Validity schema and transitions
Done when: migration applies and rolls back cleanly on a copy of the
production schema; class assignment flows through schema-constrained
extraction with the fake LLM; the sweep flips exactly past-due rows in
one transaction each with events; `stale` rows provably absent from
default retrieval and context; nothing is deleted anywhere; master
switch off = zero behavior change (golden-output comparison).

### M32 — Ranking and digests
Done when: recency factor changes ranking order in fixture cases and
leaves human-over-external ordering intact; judge payload carries age
fields; contradiction pairs from consolidation and ingestion fixtures
land in digests capped and evented; resolution round-trips through CLI
using only the existing supersession/deletion contracts (crash-seam
tested); model-suggested resolutions are stored inert and provably
never applied.

### M33 — Partitions, scenarios, posture
Done when: partition filtering holds across retrieval, context
assembly, and core memory under an adversarial scenario suite
(injection attempts to switch partition from content fail); operator
CLI reassignment works with audit events; `PHASE8_GATES.md` generator
reports expiry counts, digest latency, 0 cross-partition leaks, 0
auto-deletions; full `RISKS.md` review recorded.

---

## 9. Stop Lines — MUST NOT Build

- Automatic deletion of any memory for any lifecycle reason; expiry and
  archival are status flips, deletion remains the operator-only
  contract.
- Model-initiated or automatic contradiction resolution; digest
  suggestions carry no authority; resolutions involving a human-stated
  fact additionally require the operator to see both contents.
- Any automatic path for external memory over human facts or into core
  memory (Phase 7 rule restated: still in force, still unamended).
- Partition context set from model output, retrieved memory, or tool
  observation; cross-partition retrieval outside the operator surface.
- Push or context-injected delivery of digests (Phase 11 decides
  delivery; this phase is pull-only).
- New dependencies; new autonomous loops; any ranking change while
  `[lifecycle].enabled = false`.

If any of these seems necessary to pass a test, re-read the milestone.
