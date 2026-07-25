# BUILD_SPEC_PHASE12 — Reflective Governance: Self-Accounting (v1)

**STATUS: RATIFIED 2026-07-24, ENTRY GATE CLOSED.** Written 2026-07-19
as forward planning at the operator's request; ratified as the
normative spec for reflective-governance scope by operator direction
on 2026-07-24 (the M17 pattern: the `DECISIONS.md` entry of that date,
the `CLAUDE.md` amendments, and this renaming). Ratification confers
document authority only: the §0 entry gate is **not waived** — no
Phase 12 code may be written until every §0 item passes (or a future
recorded operator decision waives it) — and the M46 entry-time
re-ratification against the clerical-burden evidence still MUST occur.
All numeric thresholds are **provisional placeholders** until that act
confirms or replaces them.

Revised 2026-07-20 for local-model discipline (§0.3): the drafting
deliverable is narrowed from house-format design documents to
structured evidence memos — infrastructure-assembled skeletons with
bounded model narrative. Design-document drafting is now explicitly
deferred behind an operator-judged quality trial (§6.2), because
governance prose competence must be earned like everything else here.

Scope: nous participates in the *clerical* layer of its own governance
— computing posture metrics on schedule, watching recorded ledger
triggers, and drafting evidence memos and design proposals as inert
documents for the operator. Authority moves not one millimeter: no
model text ever becomes spec, policy, config, or code by any path this
phase builds. It amends **zero stop lines** (§0.2) — by design, the
phase must be buildable entirely inside existing authority, or it is
the wrong phase.

Requirement keywords as in `BUILD_SPEC.md`: MUST / MUST NOT binding;
SHOULD deviations need a `DECISIONS.md` note.

---

## 0. Entry Gate, Provenance, and Ground Rules

**Entry gate (MUST).** Implementation (M47) MUST NOT begin until:

1. Entire prior suite and posture reports green; `RISKS.md` reviewed.
2. The clerical burden is measured: the evidence memo records the
   operator-hours spent on posture generation, risk review, and
   trigger checking over the prior ≥ 30 days (placeholder), and at
   least one real instance where a recorded trigger or review was
   noticed late.
3. At least one Phase 4 §7 trigger has genuinely fired in the
   project's history, or the memo records why the pipeline is worth
   building without that precedent — stated plainly, as the weaker
   claim it is.
4. M46 governance record complete; operator re-ratification.

**Provenance.** Owner-authority adoption; Part II ledger untouched in
authority (§7) though newly *watched* by machinery this phase builds.
Declined alternative, recorded now: the operator doing all clerical
governance by hand forever — the current state, fully workable, priced
by gate item 2.

**Ground rules.** No new dependency. Dormant landing:
`[reflection].enabled = false`, zero shipped watch rows.

### 0.1 What survives unchanged (MUST) — the load-bearing section

- **No authority from model text.** The deepest rule of the
  architecture, restated as this phase's governing contract: a drafted
  memo or proposal is inert prose in the agent workspace. It is not a
  `DECISIONS.md` entry, not a spec, not a `RISKS.md` row, not a gate
  input. Only the operator moves content from the workspace into the
  repository, by hand, outside the harness.
- The agent workspace boundary: the harness's own repository, config,
  database, and spec files are not in the workspace and remain
  unreachable by every tool. This phase adds no write path toward them
  of any kind.
- Metric computation is infrastructure: the gates generators
  (`harness.eval`) compute every number from receipts and events. The
  model never computes, adjusts, or asserts a metric — it only
  *narrates* numbers the infrastructure hands it, and every number in
  a draft is mechanically checkable against its cited record ids.
- All Phase 6/10/11 machinery used for scheduling and delivery is used
  as ratified there — reflection templates are ordinary schedule
  templates; reflection reports are an ordinary Phase 11 message class
  (`governance_digest`), ratified through that phase's surface.

### 0.2 Stop-line amendments (exhaustive)

None. Phase 12 amends no stop line. If any milestone appears to
require one, the milestone is misdesigned — that is a §9 tripwire, not
an invitation.

### 0.3 Local-model discipline (MUST)

The honest constraint this phase must respect most: house-style
governance prose is beyond what the resident local model on consumer
hardware should be *assumed* to produce. Therefore infrastructure
assembles every memo's skeleton — trigger, threshold, computed values,
cited record ids — deterministically, and the model's enumerated
contribution is exactly one thing: bounded narrative fields inside
memo templates, capped per field. Nothing else. Metric computation,
watch evaluation, and digest inventories are pure infrastructure.
Full design-document drafting is deferred (§6.2) behind an
operator-judged quality trial — writing competence is trusted the way
action competence is: earned, in calendar time, on evidence.

---

## 1. What Is Being Built

1. **Scheduled posture computation** — the existing `PHASE*_GATES.md`
   generators run on a ratified schedule; regressions from the last
   green posture are recorded as structured facts.
2. **Trigger watch** — the recorded Part II §7 thresholds and
   `RISKS.md` review cadences become machine-checked rows;
   infrastructure detects a crossing and records it. Detection is not
   activation: a crossed trigger still goes through §7.1 by hand.
3. **Drafting** — inside a dispatched task, structured evidence memos
   are assembled: infrastructure builds the skeleton (trigger,
   thresholds, computed values, cited record ids) deterministically,
   the model fills bounded narrative fields, and the verifier checks
   every citation before the memo is accepted as a workspace file.
   Design-document drafting is explicitly deferred (§6.2).
4. **Governance digest** — a Phase 11 message class summarizing: new
   posture results, crossed triggers, reviews coming due, drafts
   awaiting the operator.

---

## 2. Pinned Stack

No new dependency.

## 3. Repository Layout (additions only)

```text
harness/
  reflection/
    watch.py        # trigger/cadence rows, crossing detection
    verify.py       # citation checker: every claimed id resolves
  store/
    reflection.py
    migrations/000N_reflection.sql
  cli/
    reflection.py   # watch list, crossing ack, draft inventory
tests/
  m47/ ... m48/
```

Drafts land under `<workspace>/governance_drafts/`, plain files with a
mandatory `STATUS: MODEL DRAFT — NO AUTHORITY` header the composer
injects and the verifier enforces.

## 4. Configuration

```toml
[reflection]
enabled = false
posture_cadence_days = 7          # placeholder
draft_max_bytes = 65536
max_open_drafts = 5               # composition refused beyond this
```

## 5. Database Schema (migration 000N)

```sql
CREATE TABLE governance_watches (
  watch_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('ledger_trigger','risk_review','posture')),
  reference TEXT NOT NULL,      -- e.g. 'PHASE4 §7 item C', 'RISKS row 12'
  threshold TEXT NOT NULL,      -- recorded, human-entered definition
  last_evaluated_at TEXT,
  crossed_at TEXT,              -- set once; never cleared by machinery
  acked_at TEXT                 -- operator acknowledgment
);
```

Events: `posture_computed`, `posture_regressed`, `watch_crossed`,
`watch_acked`, `draft_composed`, `draft_rejected` (citation failure),
`draft_withdrawn`. Payloads: ids, references, counts — never draft
content or metric values (values live in the generated reports, which
are themselves append-only files).

### 5.1 Transaction Contracts (MUST)

- **Crossing:** evaluation result and `watch_crossed` commit together;
  `crossed_at` is written once and only operator ack machinery touches
  the row after.
- **Draft acceptance:** citation verification, the header check, and
  `draft_composed` commit before the file is visible in the draft
  inventory; a failed verification writes `draft_rejected` and no
  file.

## 6. Behavioral Contracts

### 6.1 Watch registry
Watches are entered by the operator (CLI), transcribing thresholds
already recorded in ratified text; the CLI displays the source line
being transcribed. Machinery evaluates and records; it never edits a
threshold. A crossed watch changes nothing in the running system —
it is a fact awaiting a human.

### 6.2 Drafting
Memo composition is a scheduled or user-requested task action whose
template names the memo kind (evidence memo, risk-row note). The
skeleton — trigger, threshold, computed values, record ids and
excerpts — is assembled by infrastructure; the model's contribution is
the template's bounded narrative fields only (§0.3). The verifier then
re-resolves every cited id and re-checks every quoted number against
the store before acceptance. A memo that addresses its own phase's
scope (this spec, its watches, its verifier) is rejected by kind — no
self-referential proposals.

**Deferred — design-document drafting.** Composing full house-format
design drafts is out of v1: it assumes writing competence the resident
local model has not demonstrated, and this project does not build on
assumed competence. Activation requires an operator-judged quality
trial over the accepted memo corpus (the Exa keep/drop pattern: a
recorded sample, judged, decision in `DECISIONS.md`) plus an amendment
to this section — not a reinterpretation of it.

### 6.3 The operator loop
The CLI lists open drafts, crossed watches, and due reviews in one
inventory; the `governance_digest` class (if ratified in Phase 11's
surface) delivers the same inventory on cadence. Acting on any of it
— ratifying, amending, dismissing — happens where it always has:
in the repository, by hand, recorded in `DECISIONS.md`.

## 7. Relation to the Phase 4 Part II Ledger
Untouched in authority. The ledger becomes *watched*: its recorded
triggers gain machine evaluation and late-notice protection. Every
crossing still requires the full §7.1 protocol, human-executed, before
any code.

## 8. Milestones and Acceptance Criteria

### M46 — Governance (no code)
Re-ratification with the clerical-burden memo; `DECISIONS.md` entry
with declined alternative; `RISKS.md` rows (automation complacency —
the operator rubber-stamping model drafts; watch-transcription error;
verifier blind spots); `CLAUDE.md` amendments.
Done when: merged, suite green, no source change.

### M47 — Watches, posture cadence, drafting pipeline
Done when: watch CRUD round-trips with source-line display and audit
events; crossing detection fires exactly once per threshold crossing
under crash injection; scheduled posture runs produce reports
byte-compatible with the hand-run generators; a fixture draft with
valid citations is accepted with the mandatory header, one with a
dangling id or altered number is rejected with `draft_rejected`;
self-referential draft kinds are rejected; drafts are provably
confined to the workspace (no path toward repo, config, or DB).

### M48 — Scenarios and posture
Done when: adversarial suite passes — injected content steering draft
composition toward fabricated evidence (verifier catches altered
numbers), draft-count exhaustion, watch rows attempting to reference
un-ratified text (transcription check), digest delivery carrying
exactly the inventory; `PHASE12_GATES.md` reports 0 authority
escapes (no draft content in any decision surface), 100% citation
verification, 0 unacked crossings older than the cadence;
full-series `RISKS.md` review recorded — this gate reviews the five
Phase 8–12 risk sets together.

## 9. Stop Lines — MUST NOT Build

- Any path by which model output becomes spec, decision, risk row,
  config, code, watch threshold, or gate input. The verifier verifies
  citations; it never promotes content.
- Write access of any kind toward the repository, `config.toml`, the
  database file, or spec documents; drafts exist only in the
  workspace.
- Machinery that acts on a crossed watch: no auto-activation, no
  auto-amendment, no auto-filed decisions, ever.
- Self-referential governance: no drafts about this phase's own
  scope, watches, or verifier; no watch rows watching this phase into
  more authority.
- Fabricatable evidence: no metric in a draft that the verifier
  cannot independently recompute; no citations to model-generated
  content presented as records.
- Any stop-line amendment. This phase's identity is that it needs
  none; a version of it that needs one has become a different, more
  dangerous proposal and must be re-designed from provenance up.

If any of these seems necessary to pass a test, re-read the milestone
— and for this phase specifically, re-read §0.1 first.
