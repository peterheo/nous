# BUILD_SPEC_PHASE9 — Earned Autonomy: Standing Grants (v1)

**STATUS: RATIFIED 2026-07-24; ENTRY GATE WAIVED 2026-08-05; M34–M37
COMPLETE.** The §0 entry gate below reserved a waiver to "a future
recorded operator decision", and on 2026-08-05 the operator took it:
items 2 and 3 were unsatisfied — the clean-fire window stood well short
of 30 and the corrections re-arm could not close before 2026-08-08 —
and M36–M37 were built anyway, by direction, with `[grants].enabled`
set true in the deployed configuration. The `DECISIONS.md` entry of
that date is the recorded governance change (the M17 pattern).

Two things the waiver did **not** do, stated here because a reader
arriving at §0 will otherwise assume it did. It did not touch §9: every
stop line binds, and the granting surface still refuses an ineligible
pair. It did not confirm any threshold: every numeric value in this
document remains a provisional placeholder, and the M34 re-ratification
against real evidence is still owed. The measured consequence is that
the shipped surface can issue no grant at all — the live ledger reports
zero eligible pairs across 76 — so "enabled" currently means an empty
standing path, and the first real grant still waits on evidence.

Written 2026-07-19
as forward planning at the operator's request; ratified as the
normative spec for standing-grant scope by operator direction on
2026-07-24 (the M17 pattern: the `DECISIONS.md` entry of that date is
the recorded governance change, together with the `CLAUDE.md`
amendments and this renaming). Ratification confers document authority
only. Unlike Phase 8, the §0 entry gate was **not waived at
ratification**: no Phase 9 code could be written until every §0 item
passed — or a future recorded operator decision waived it, which is
what the 2026-08-05 decision above did — and the M34 entry-time
re-ratification
against real evidence still MUST occur and remains the act that
confirms or replaces every numeric threshold, all of which are
**provisional placeholders** until then. This is the highest-stakes
document in the series: it is the phase where the human leaves
selected action loops. It amends **exactly two stop lines** (§0.2) and
not one word more; those amendments are ratified as text but become
operative only through this spec's own machinery — until M36 ships and
a grant row exists, every prior stop line binds behavior verbatim.

Revised 2026-07-20 for local-model discipline (§0.3): this phase adds
zero resident-model calls — noted explicitly so the constraint is a
recorded property, not an accident.

Clarified 2026-07-28 by operator direction, without waiving any gate:
§0 item 2 is measured as a consecutive qualifying window. The failed
prototype fire remains attributed in the lifetime record; it cannot
count as clean, and it does not make the calendar-time gate impossible
to satisfy forever.

Scope: converting confirmation from a binary interactive gate into a
graduated, evidence-accumulated, operator-granted, budget-bounded,
instantly-forfeitable standing authority — per (tool, argument-shape)
grant, never wholesale.

Requirement keywords as in `BUILD_SPEC.md`: MUST / MUST NOT binding;
SHOULD deviations need a `DECISIONS.md` note.

---

## 0. Entry Gate, Provenance, and Ground Rules

**Entry gate (MUST) — WAIVED 2026-08-05 for M36–M37.** The four items
below stand as the written requirement and as the record of what was
skipped; items 1 and 4 held, items 2 and 3 did not. Nothing here is
retroactively marked satisfied. Implementation MUST NOT have begun
until:

1. Entire prior suite and all posture reports green; full `RISKS.md`
   review at this gate recorded.
2. The design v7 §9.3 calendar-time gate is satisfied with margin:
   ≥ 30 clean unattended scheduled fires (placeholder), zero incident
   rows attributed to scheduled origination.
3. A corrections baseline exists: the durable history demonstrates
   ≥ 50 confirmed external executions (placeholder) across ≥ 2 distinct
   tools, with the operator's observed correction rate recorded in the
   evidence memo (if corrections were never tracked, M35 builds the
   tracking and the gate for M36 re-arms on 14 more days of data).
4. The M34 governance record is complete and the operator has
   re-ratified this document against the memo — including explicit
   re-affirmation of §0.2, since this phase spends the architecture's
   central safety property.

**Item 2 measurement rule (MUST).** The evidence is one consecutive
qualifying window, not a lifetime claim that scheduled origination has
never failed. A clean fire reaches `completed` unattended, within its
ratified template authority and budgets, without a failed attempt,
operator input, or an incident attributed to scheduled origination. A
later scheduled opportunity that misses, skips, caps, parks, expires, or
fails — or any newly attributed scheduled-origin incident — resets the
current window to zero. Every non-clean attempt remains visible in the
lifetime evidence memo. The 2026-07-25 09:00Z prototype failure is
therefore retained as pre-window evidence; the current candidate window
opened with `heartbeat-v2` at 2026-07-25 21:00Z. This clarification
weakens no threshold and authorizes no M36 implementation before the
window and every other §0 item pass.

**Provenance.** Owner-authority adoption. The Part II ledger is
untouched (§7). The declined alternative, recorded now: keeping
confirmation binary forever. It is safe, already built, and caps the
assistant at "secretary who must interrupt you"; the operator declines
it knowingly or this phase does not happen.

**Ground rules.** No new dependency. Dormant landing:
`[grants].enabled = false`, zero shipped grant rows; with the switch
off, gateway behavior is byte-identical to Phase 6.

### 0.1 What survives unchanged (MUST)

- Model proposes, infrastructure decides. The model's dispatch path is
  identical whether or not a grant exists; it MUST NOT be able to
  observe, query, or be told grant or ledger state (§6.5).
- Confirmation binding semantics for everything not covered by a live
  grant; disclosure rows before network I/O; receipts, audit events,
  secrets scanning, caps — all unchanged on every path including the
  standing path.
- Every attach/ratification surface of Phases 4–7; MCP drift semantics
  (extended, not weakened, by §6.6).
- Payment, financial, account-creation prohibitions — no grant can
  exist for them because the tools cannot exist (unamended).

### 0.2 Stop-line amendments (exhaustive)

- `BUILD_SPEC_PHASE4.md` §6.5 (`confirmation_policy: "always"` on
  external mutations) — AMENDED: the operator management surface MAY
  attach a **standing grant** to a (tool, argument-shape) pair, under
  which a matching dispatch executes without interactive confirmation,
  within the grant's budgets. Everything outside a live grant's exact
  match keeps `"always"`. Grants are created only by the operator, only
  after the §6.3 eligibility evidence exists, and never automatically.
- `BUILD_SPEC_PHASE6.md` (v1 read-and-report; anything
  confirmation-gated parks for a human) — AMENDED: a scheduled task MAY
  execute an action covered by a live standing grant unattended, within
  budgets; anything not covered still parks. This is the operational
  point of the phase and the amendment the design v7 §9.3 gate was
  written for.

Every other stop line in every prior spec remains in force, including
Phase 5 §9 in full (a grant never relaxes discovery, policy, or server
rules) and Phase 7's zero-amendment rule.

### 0.3 Local-model discipline (MUST)

This phase adds **zero resident-model calls**. Trust arithmetic, shape
matching, budgets, and forfeiture are pure infrastructure —
deliberately, because autonomy earned by evidence must not depend on
model judgment anywhere in its loop. The founding constraint (local
llama.cpp on consumer hardware) is untouched, and no milestone may
introduce a model call to satisfy an acceptance criterion.

---

## 1. What Is Being Built

1. **Corrections capture** — undo/edit/explicit-flag signals become
   durable, attributable evidence rows.
2. **Trust ledger** — per (tool, argument-shape): clean-execution
   counts, correction counts, calendar span; computed from receipts and
   corrections, never self-reported.
3. **Standing grants** — operator-created, exhaustively-shaped,
   budget-bounded, audited; a gateway fast-path that honors them.
4. **Forfeiture** — any correction, revocation, drift, or anomaly
   suspends the grant atomically and resets its evidence.

---

## 2. Pinned Stack

No new dependency. Grant shapes are constrained JSON evaluated by the
existing validator machinery; no expression language, no pattern
matching beyond exact values and closed numeric/enum ranges.

## 3. Repository Layout (additions only)

```text
harness/
  grants/
    ledger.py       # evidence computation from receipts + corrections
    shapes.py       # argument-shape definition + exact matching
  store/
    grants.py
    migrations/000N_grants.sql
  cli/
    grants.py       # eligibility report, grant/revoke/ack, budgets
tests/
  m35/ ... m37/
```

`harness/tools/gateway.py` gains the standing-path check; the
management API gains `/grants*` routes with the same
never-model-reachable properties as `/mcp/servers*`.

## 4. Configuration

```toml
[grants]
enabled = false
eligibility_min_clean = 30        # placeholder
eligibility_min_days = 14         # placeholder
eligibility_max_corrections = 0
default_daily_budget = 5          # per grant, placeholder
global_daily_standing_cap = 20    # all grants combined, placeholder
```

## 5. Database Schema (migration 000N)

```sql
CREATE TABLE corrections (
  correction_id TEXT PRIMARY KEY,
  action_id TEXT NOT NULL,          -- receipt/action it corrects
  kind TEXT NOT NULL CHECK (kind IN ('undo','edit','flag','revoke_context')),
  created_at TEXT NOT NULL
);

CREATE TABLE standing_grants (
  grant_id TEXT PRIMARY KEY,
  tool_id TEXT NOT NULL,
  shape TEXT NOT NULL,              -- constrained-JSON argument shape
  shape_sha256 TEXT NOT NULL,
  daily_budget INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active','suspended','revoked')),
  evidence_snapshot TEXT NOT NULL,  -- counts+span at grant time
  granted_at TEXT NOT NULL,
  suspended_reason TEXT
);
```

Events: `correction_recorded`, `grant_eligible` (informational, to the
operator report only), `grant_created`, `grant_matched`,
`grant_budget_exhausted`, `grant_suspended`, `grant_revoked`,
`grant_reinstated`. Payloads: ids, hashes, counts — never argument
values.

### 5.1 Transaction Contracts (MUST)

- **Grant mutation:** row change + audit event, one transaction (the
  Phase 5 server-mutation pattern).
- **Standing execution:** the gateway's grant-match check, budget
  decrement, and `grant_matched` event commit with the dispatch's
  existing disclosure transaction; budget exhaustion discovered here
  parks the action (never drops, never queues).
- **Forfeiture:** correction row (or drift/anomaly signal), grant
  `active → suspended`, and event commit atomically; in-flight matched
  actions are unaffected (already disclosed), subsequent dispatches
  park.

## 6. Behavioral Contracts

### 6.1 Argument shapes
A shape binds every parameter of the tool: each is an exact value, a
closed enum, or a bounded numeric/date range. No wildcards, no regex,
no omitted parameters (an absent-in-shape parameter present in a
dispatch is a non-match). Matching is exact and total; any non-match
takes the confirmation path silently.

### 6.2 Ledger
Computed, never stored as authority: counts derive from receipts joined
to corrections at read time; the grant stores only a snapshot for the
audit trail. Eligibility (≥ `eligibility_min_clean` clean matching
executions over ≥ `eligibility_min_days`, ≤ `eligibility_max_corrections`)
unlocks nothing by itself — it makes the pair *visible* in the
operator's eligibility report.

### 6.3 Granting
CLI/API only, with the eligibility evidence displayed and stored in
`evidence_snapshot`. The surface refuses grants for: tools absent from
the registry; MCP tools whose current snapshot is un-acked; any tool
whose `data_categories` include outbound third-party communication
(v1 hard refusal — see §9); shapes failing §6.1.

### 6.4 Budgets
Per-grant daily budget plus `global_daily_standing_cap`, both enforced
in the dispatch transaction, both parking on exhaustion with
`grant_budget_exhausted`. Budget raises are a new grant (old one
revoked, new evidence snapshot), never an edit.

### 6.5 Model opacity
No grant, ledger, budget, or eligibility state appears in model
context, tool descriptions, capability catalogs, or observations. A
parked action reads identically whether it parked for confirmation or
budget. Tests assert byte-level absence.

### 6.6 Forfeiture
Suspends on: any correction attributed to a matched action; operator
revoke; MCP drift on the underlying tool (extends Phase 5 §6.6 — drift
already reverts policy, now also suspends grants); server disable or
removal; three consecutive failures of the tool. Reinstatement is a new
operator act requiring fresh eligibility over a fresh window.

## 7. Relation to the Phase 4 Part II Ledger
Untouched; the ledger's own §7.1 protocol still governs its items.

## 8. Milestones and Acceptance Criteria

### M34 — Governance (no code)
This file re-ratified with the evidence memo; `DECISIONS.md` entry
recording the declined alternative; `RISKS.md` rows (grant-shape
drafting error, correction-signal gaps, budget-bounded blast radius,
model-inference-of-grant-state); `CLAUDE.md` amendments.
Done when: documents merged, suite green, no source change.

### M35 — Corrections and ledger (evidence only, no behavior change)
Done when: correction kinds round-trip from CLI and chat surfaces to
rows attributed to actions; ledger computation matches hand-computed
fixtures including calendar-span and correction-reset math;
eligibility report lists exactly the qualifying pairs; gateway behavior
provably unchanged (golden comparison, switch on and off).

### M36 — Grants, standing path, forfeiture
Done when: a granted shape executes unattended end-to-end (scheduled
fixture) with disclosure, receipts, secrets scan, caps intact and
`grant_matched` in the dispatch transaction; every §6.1 non-match takes
confirmation; budgets park at the boundary under crash injection
(exactly-once decrement); every §6.6 trigger suspends atomically;
refused-grant classes are refused; model-opacity assertions pass.

### M37 — Abuse scenarios and posture
Done when: adversarial suite passes — injection attempts to widen
shapes, infer grant state, or burn budgets via retries; drift-suspend
race with in-flight actions; recovery-time grant checks (a suspension
during downtime parks queued actions); `PHASE9_GATES.md` reports
0 ungranted unattended executions, 0 budget overruns, 100% forfeiture
latency ≤ one dispatch, 0 model-context leaks of grant state.

## 9. Stop Lines — MUST NOT Build

- Automatic graduation: eligibility never creates, widens, reinstates,
  or extends a grant. Every grant is an operator act.
- Trust transfer: no evidence aggregation across tools, shapes,
  servers, or time-windows beyond the pair's own history.
- Model-visible trust state, or any model influence on ledger inputs
  other than performing actions (self-reported success never counts).
- Grants over outbound third-party communication (email send,
  messaging) in this phase — a future phase may propose it against its
  own evidence; this spec deliberately cannot.
- Wildcard, regex, or open-ended shapes; shape edit-in-place; budget
  edit-in-place.
- Grants on payment/financial/account-creation (impossible by
  construction; restated for the exhaustive record).
- Any weakening of disclosure, receipts, or secrets scanning on the
  standing path — "unattended" changes who watches, never what is
  recorded.

If any of these seems necessary to pass a test, re-read the milestone.
