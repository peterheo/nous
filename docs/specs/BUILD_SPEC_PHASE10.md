# BUILD_SPEC_PHASE10 — Long-Horizon Goals (v1)

**STATUS: RATIFIED 2026-07-24, ENTRY GATE CLOSED.** Written 2026-07-19
as forward planning at the operator's request; ratified as the
normative spec for long-horizon-goal scope by operator direction on
2026-07-24 (the M17 pattern: the `DECISIONS.md` entry of that date,
the `CLAUDE.md` amendments, and this renaming). Ratification confers
document authority only: the §0 entry gate is **not waived** — no
Phase 10 code may be written until every §0 item passes (or a future
recorded operator decision waives it), including its hard dependency
on a built, green, production-proven Phase 9 — and the M38 entry-time
re-ratification against real evidence still MUST occur. All numeric
thresholds are **provisional placeholders** until that act confirms or
replaces them.

Revised 2026-07-20 for local-model discipline (§0.3): long-horizon
competence is bounded, not assumed — planner insufficiency routes to
the user, and every model call is enumerated.

Scope: durable goal objects that outlive a single task — user-stated
objectives spanning days to weeks ("track the visa application", "plan
the October trip") that originate bounded sub-tasks over time, carry
their own budgets and horizons, and report progress. It amends
**exactly one stop line** (§0.2); that amendment is ratified as text
but becomes operative only through this spec's own machinery — until a
user-ratified goal row exists, every prior origination rule binds
behavior verbatim.

Requirement keywords as in `BUILD_SPEC.md`: MUST / MUST NOT binding;
SHOULD deviations need a `DECISIONS.md` note.

---

## 0. Entry Gate, Provenance, and Ground Rules

**Entry gate (MUST).** Implementation (M39) MUST NOT begin until:

1. Entire prior suite and posture reports green; `RISKS.md` reviewed.
2. Phase 9 is built, `PHASE9_GATES.md` is green, and ≥ 1 standing grant
   (placeholder) has operated cleanly in production for ≥ 14 days — a
   goal system whose every step parks is a to-do list; the honest
   dependency is autonomy first.
3. The evidence memo cites ≥ 3 real requests (placeholder) in the
   durable history that a bounded single task could not serve — the
   multi-session shape must be demonstrated, not assumed.
4. M38 governance record complete; operator re-ratification of this
   document against the memo.

**Provenance.** Owner-authority adoption; Part II ledger untouched
(§7). Declined alternative, recorded now: the operator re-issuing the
request each time and letting memory carry continuity — workable,
already available, and the measure this phase must beat in the memo.

**Ground rules.** No new dependency. Dormant landing:
`[goals].enabled = false`, zero shipped goal rows.

### 0.1 What survives unchanged (MUST)

- Every sub-task a goal originates is an ordinary task: full Phase 3
  bounds (steps, tool calls, deadline), Phase 4 receipt classes and
  confirmation, Phase 9 grants-or-park semantics. A goal grants no
  action authority whatsoever; it only supplies origination and
  continuity.
- Phase 6 scheduling machinery is the only wake mechanism; its caps
  (fires/day, overlap-skip, catch-up bounds) apply to goal wakes and
  are shared, not duplicated.
- Memory contracts: goal progress notes ride the existing provenance
  schema; no new memory class, no new path into core.
- Push notices remain template-name-and-status only (content delivery
  is Phase 11, not this phase).

### 0.2 Stop-line amendments (exhaustive)

- `BUILD_SPEC_PHASE6.md` §0.2's amended origination rule ("tasks start
  only from an explicit request or an operator-ratified schedule") —
  AMENDED: a task may additionally originate from an **active,
  user-ratified goal** at one of that goal's scheduled wakes. Goal
  creation is itself an explicit user request confirmed
  interactively; a goal is thus a named, bounded, revocable extension
  of the request that created it — never a new autonomous source.

Every other stop line in every prior spec remains in force, including
both Phase 9 amendments exactly as ratified there.

### 0.3 Local-model discipline (MUST)

The resident model is a local llama.cpp model on consumer hardware;
this phase MUST NOT assume more. New resident-model calls, enumerated
exhaustively:

1. **Goal creation extraction** (§6.1): statement verbatim plus
   criteria/horizon/cadence as short structured fields; the user
   confirms the rendered result, which is the check on extraction
   quality — a bad extraction is caught at the confirmation, not
   trusted past it.
2. **Checkpoint summary** (§6.2): structured fields — an outcome enum
   plus capped text — not free prose.
3. **Completion proposal** (§6.3): binary; the user disposes.

Goal wakes reuse the existing bounded planner unchanged. A wake whose
next step the planner cannot produce within the existing revision caps
records a `needs_user` disposition and routes to the user instead of
iterating — long-horizon competence is bounded by construction, not
assumed of the model.

---

## 1. What Is Being Built

1. **Goal objects** — durable rows: statement, success criteria,
   horizon, wake cadence, budgets, status.
2. **Origination** — goal wakes (via Phase 6 scheduler) dispatch
   ordinary bounded sub-tasks with goal context injected.
3. **Continuity** — a per-goal progress log (checkpoint summaries,
   sub-task outcomes, open questions) that survives between wakes and
   is injected at the next one.
4. **Lifecycle** — progress reports, horizon expiry, renewal,
   completion, cancellation; all terminal transitions visible to the
   user.

---

## 2. Pinned Stack

No new dependency.

## 3. Repository Layout (additions only)

```text
harness/
  goals/
    lifecycle.py    # states, budgets, renewal, expiry
    context.py      # checkpoint assembly + injection budget
  store/
    goals.py
    migrations/000N_goals.sql
  cli/
    goals.py        # list/show/pause/renew/cancel; wake-now for testing
tests/
  m39/ ... m41/
```

## 4. Configuration

```toml
[goals]
enabled = false
max_active_goals = 3            # placeholder
max_horizon_days = 60           # placeholder; longer requires renewal
max_subtasks_per_day = 2        # per goal, placeholder
renewal_required_days = 14      # user must re-affirm every N days
checkpoint_max_chars = 4000     # injected goal context budget
```

## 5. Database Schema (migration 000N)

```sql
CREATE TABLE goals (
  goal_id TEXT PRIMARY KEY,
  statement TEXT NOT NULL,          -- user's words, verbatim
  success_criteria TEXT NOT NULL,   -- schema-constrained at creation
  horizon TEXT NOT NULL,            -- absolute date
  cadence TEXT NOT NULL,            -- named schedule (Phase 6 template)
  status TEXT NOT NULL CHECK (status IN
    ('active','paused','awaiting_renewal','completed','cancelled','expired')),
  created_at TEXT NOT NULL,
  last_affirmed_at TEXT NOT NULL,
  closed_at TEXT
);

CREATE TABLE goal_checkpoints (
  goal_id TEXT NOT NULL REFERENCES goals(goal_id),
  seq INTEGER NOT NULL,
  task_id TEXT,                     -- originating sub-task, if any
  summary TEXT NOT NULL,            -- schema-constrained output
  created_at TEXT NOT NULL,
  PRIMARY KEY (goal_id, seq)
);
```

Events: `goal_created`, `goal_wake`, `goal_subtask_dispatched`,
`goal_checkpointed`, `goal_renewal_requested`, `goal_renewed`,
`goal_paused`, `goal_completed`, `goal_cancelled`, `goal_expired`.
Payloads: ids, seq numbers, statuses — never statement or summary
content.

### 5.1 Transaction Contracts (MUST)

- **Creation:** goal row, its Phase 6 schedule registration, and
  `goal_created` commit in one transaction; the confirmation that
  ratifies the goal binds statement + criteria + horizon + cadence +
  budgets (the Phase 4 binding pattern applied to a goal).
- **Wake:** budget check, sub-task dispatch, and `goal_wake` /
  `goal_subtask_dispatched` are one transaction with the scheduler's
  exactly-once marker; a wake that would exceed any budget records
  `goal_wake` with a skipped disposition and dispatches nothing.
- **Checkpoint:** sub-task terminal state and its checkpoint row commit
  together — a goal can never hold a checkpoint for a task that did
  not reach that state, nor lose the outcome of one that did.
- **Terminal transitions:** status change + event + schedule
  deregistration, one transaction.

## 6. Behavioral Contracts

### 6.1 Creation and ratification
Goals are created only from an explicit user request in conversation,
via a schema-constrained control call producing statement (verbatim),
criteria, horizon, and cadence, then confirmed interactively with all
four displayed. `max_active_goals` is enforced at creation. The model
MUST NOT create, extend, or resurrect a goal from retrieved memory,
ingested content, or its own inference.

### 6.2 Wakes and sub-tasks
A wake assembles context: goal statement, criteria, the checkpoint log
tail within `checkpoint_max_chars`, and days-to-horizon. The sub-task
is then an ordinary task in every respect (§0.1), planned by the
existing bounded planner with §0.3's `needs_user` routing on planner
insufficiency. Checkpoint summaries are structured schema-constrained
output at sub-task end — an outcome enum plus capped text fields, not
free prose — and are the *only* cross-wake memory a goal has — goals do not write
general memories about themselves; anything worth remembering globally
flows through normal extraction with normal provenance.

### 6.3 Renewal and expiry
`renewal_required_days` after `last_affirmed_at`, the goal transitions
to `awaiting_renewal`: wakes stop, the goal appears in the operator
surface, and only an explicit user renewal (`goal_renewed`,
re-binding horizon) reactivates it. Horizon expiry is terminal
(`expired`) with a final checkpoint. Completion requires the success
criteria met AND user confirmation — the model proposes completion, the
user disposes. Cancellation is always available and takes effect at
the transition, with in-flight sub-tasks cancelled through the existing
task-cancellation path.

### 6.4 Budget interactions
Goal wakes count against Phase 6 global fire caps; goal sub-task
actions count against Phase 9 grant budgets. Nothing about being
goal-originated raises any cap anywhere (asserted by test).

## 7. Relation to the Phase 4 Part II Ledger
Untouched.

## 8. Milestones and Acceptance Criteria

### M38 — Governance (no code)
Re-ratification with evidence memo; `DECISIONS.md` entry with declined
alternative; `RISKS.md` rows (zombie goals, checkpoint drift from
reality, renewal fatigue, budget interaction complexity); `CLAUDE.md`
amendments. Done when: merged, suite green, no source change.

### M39 — Goal store and lifecycle
Done when: creation binds and commits per §5.1 under crash injection;
every legal and illegal state transition is enforced; renewal and
expiry sweeps flip exactly the due rows; CLI round-trips all
operations with audit events; `enabled = false` = zero schedules
registered, zero behavior change.

### M40 — Origination, continuity, reporting
Done when: a wake dispatches an ordinary sub-task with injected
context under the char budget; checkpoints commit with terminal states
under crash seams; a confirmation-gated action inside a goal sub-task
parks exactly as in Phase 6 and a granted one executes exactly as in
Phase 9 (both proven against the same fixtures those phases use);
model attempts to create/extend goals from context fail closed;
completion requires user confirmation.

### M41 — Scenarios and posture
Done when: adversarial suite passes — injected content proposing
goals, checkpoint summaries attempting authority claims (inert),
cap-evasion via goal multiplication (creation cap), wake storms after
downtime (bounded catch-up inherited from Phase 6);
`PHASE10_GATES.md` reports 0 non-ratified originations, 0 cap
violations, renewal enforcement at 100%, all terminal transitions
user-visible.

## 9. Stop Lines — MUST NOT Build

- Goal creation, extension, renewal, horizon change, or budget change
  from anything but an explicit interactive user act. No model-,
  memory-, schedule-, or ingestion-initiated goals.
- Goals creating goals; sub-tasks creating goals; recursion of any
  depth.
- Self-extending deadlines, self-raising budgets, or wake cadences the
  user did not confirm.
- Any action authority derived from goal status — a goal never relaxes
  confirmation, grants, budgets, or caps.
- Goal state or checkpoint content in push notices (Phase 11 scope).
- Unbounded checkpoint logs (the injection budget is also a retention
  bound: older entries are summarized through the existing
  consolidation machinery, never silently dropped).
- New dependencies; new schedulers; any wake path outside Phase 6
  machinery.

If any of these seems necessary to pass a test, re-read the milestone.
