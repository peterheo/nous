# BUILD_SPEC_PHASE6 — Scheduled Task Origination (v1)

Normative for Phase 6 scope only: operator-ratified schedules firing
operator-ratified task templates. Where this file and prior text differ
on that scope, this file wins, but only through the single stop-line
amendment its §0.2 names exhaustively; every stop line not named there
remains in force. Its §0 entry gate governs M23+.

---

## 0. Entry Gate, Provenance, and Ground Rules

**Entry gate (MUST).** Implementation (M23) MUST NOT begin until:

1. Phase 5 is fully built: M18–M21 green alongside the entire prior
   suite, and the M21 posture report is green.
2. The M22 governance record is complete: this file, the `DECISIONS.md`
   entry dated 2026-07-18 (stop-line amendment plus the three recorded
   decisions), the three `RISKS.md` rows, and the `CLAUDE.md`
   authority/workflow amendments. This record is complete as of
   2026-07-18.

**Provenance (recorded, not negotiable later).** Phase 6 is a deliberate
authority decision by the project owner, directed 2026-07-18, not a
§7-style metric-triggered activation. The justification is a product
goal: an assistant that can only react to a typed request cannot deliver
digests, standing checks, or reviews. The §7 protocol survives intact
for every §7 item (§7 of `BUILD_SPEC_PHASE4.md` is untouched by this
file); this paragraph exists so a future reader cannot mistake Phase 6
for evidence that the measured-sophistication discipline was abandoned.

**Chronology note.** M22 (governance, no code) was recorded 2026-07-18,
the same day Phase 5's implementation milestones were being completed in
parallel (M20 committed, M21 in progress at recording time). Milestone
ordering constraints are per-phase and are unaffected: Phase 5 finishes
M21 in order, and Phase 6 implementation waits behind the entry gate
above regardless of when this record was written. Precedent: M17 was
likewise a governance-only milestone recorded before any Phase 5 code
existed.

**Ground rules.** `BUILD_SPEC.md` §0 applies unchanged. No new
dependencies: cron parsing is a bounded five-field subset implemented in
`harness/` (§5.2) — no croniter. Landing is dormant:
`[schedules].enabled` defaults to `false` and the shipped database
contains zero template and zero schedule rows.

### 0.1 What survives unchanged (MUST)

- The bounded agent loop, budgets, checkpointing, loop detection, and
  startup recovery. A scheduled task is a normal task in every respect
  after creation.
- Confirmation semantics for every action class. **Scheduling grants no
  new action authority**: a scheduled task holds exactly the authority a
  `POST /task` task holds, and anything that would ask the user still
  asks the user (§5.5). There is no unattended confirmation of any kind
  in v1 (recorded decision 1, §0.3).
- Deny-by-default egress, the allowlist semantics, the MCP host
  partition, credential rules, and all prior transaction contracts.
- The prohibition on context-sourced authority: no tool output, memory,
  or model text can create, modify, enable, or disable a schedule or
  template, in exact parallel to the Phase 5 server-store rule.

### 0.2 Stop-line amendments (exhaustive)

Exactly one stop line is amended. Named by its full bullet:

- `BUILD_SPEC_PHASE3.md` §9: "Autonomous task creation — tasks start
  only from an explicit `POST /task`. No cron, no triggers, no
  self-scheduling." — AMENDED: tasks may additionally start from an
  **operator-ratified schedule** firing an **operator-ratified task
  template**, both stored in the database and mutated only through the
  authenticated operator management surface, every mutation committing
  atomically with its audit event. Model-initiated scheduling remains
  forbidden in full: no tool, no decision type, no MCP registration, and
  no context content can create or alter schedules or templates. A task
  MUST NOT create a task, scheduled or otherwise.

Every other stop line in all four prior specs remains in force,
explicitly including: "Autonomous egress outside a task action" (a fire
performs zero egress; only the fired task's actions do, under unchanged
rules); multi-agent orchestration; one active decision per task;
`fire_and_forget` production tools; payment/financial/account actions.

### 0.3 Recorded decisions (2026-07-18)

Directed by the project owner, adopting the design draft's
recommendations:

1. **Standing confirmations are excluded from v1.** Scheduled tasks are
   read-and-report: any action requiring confirmation parks per §5.5.
   The re-proposal path is defined in §5.6 and is an amendment to this
   file with its own `RISKS.md` row, considered only after ≥ 30 clean
   unattended fires are on record.
2. **Global fire cap defaults to 12 per day** (`max_fires_per_day`).
3. **Template placeholders are `{date}` and `{yesterday}` only**,
   expanded at fire time from the scheduled fire timestamp as ISO dates
   (§5.2). No other placeholder syntax is recognized; unknown braces are
   literal text.

---

## 1. What Is Being Built

Three things, and deliberately nothing more:

1. **Task templates** — the ratification unit. A template is a named,
   operator-entered goal text (with the §0.3 placeholders), a recorded
   purpose, and optional per-template budget overrides no higher than
   the config defaults. Phase 5 moved the closed set from tools to
   servers; Phase 6 moves task origination from per-invocation to
   per-template. Ratifying a template is the act of deciding "this kind
   of task may run unattended."
2. **Schedules** — a cron expression binding one template to a cadence,
   with an enable flag, overlap policy, and catch-up policy.
3. **Firing machinery** — the worker starts due scheduled tasks with
   exactly-once semantics, bounded catch-up after downtime, and delivery
   of results through existing surfaces.

Non-goals for this phase: event triggers (file-watch, webhook, "when X
happens"), model-proposed schedules, schedule chaining, unattended
external action of any kind, and any new delivery channel. Cadence-fired
templates only.

## 2. Repository Layout (additions only)

```
harness/
  schedule/
    cron.py        # five-field cron subset: parse + next_fire_at
    fire.py        # due-schedule scan, task creation, catch-up
  store/
    schedules.py   # templates + schedules
  api/             # operator surface routes added to app.py
  cli/
    schedule.py    # wraps the operator surface
```

## 3. Configuration (additions to `config.toml`)

```toml
[schedules]
enabled = false            # dormant by default
max_fires_per_day = 12     # global cap across all schedules (§0.3)
catch_up_grace_s = 3600    # missed fire older than this is skipped+logged
default_task_deadline_s = 3600
```

## 4. Database Schema (migration 0005)

`task_templates(template_id, name UNIQUE, goal_template, purpose,
budget_overrides_json NULL, created_at, disabled_at NULL)`

`schedules(schedule_id, template_id REFERENCES task_templates, cron_expr,
enabled, overlap_policy CHECK IN ('skip'), next_fire_at, last_fired_at
NULL, created_at)` — `overlap_policy` admits only `'skip'` in v1; the
column exists so a future value is a migration, not a redesign.

`tasks` gains `origin TEXT NOT NULL DEFAULT 'api'`
(`'api'` | `'schedule:<schedule_id>'`) — provenance of every task,
queryable, shown in `GET /task/{id}` and the CLI.

The name `standing_confirmations` is reserved for the §5.6 amendment and
MUST NOT appear in migration 0005.

### 4.1 Transaction Contracts (MUST — additions)

- **Template/schedule mutation**: the row write and its audit event
  commit in one transaction, exact parallel of the Phase 5 server-store
  contract. No mutation exists without its event.
- **Fire**: task insert (with `origin`), `schedules.last_fired_at` +
  `next_fire_at` update, and the `schedule_fired` event commit in one
  transaction. Crash before commit → the fire never happened and will
  be re-evaluated; crash after → the task exists and the schedule has
  advanced. A given `(schedule_id, scheduled_fire_time)` pair MUST
  produce at most one task, enforced by a uniqueness probe inside the
  transaction — the reminder stack's marker-idempotent `MISSED:`
  pattern, applied at origination.

## 5. Behavioral Contracts

### 5.1 Operator surface

`POST/GET/DELETE /template`, `POST/GET/DELETE /schedule`,
`POST /schedule/{id}/enable|disable`, bearer rules unchanged, all wrapped
by `cli/schedule.py`. Deleting a template with live schedules is refused;
disable cascades. This surface is the only writer of these tables, and —
mirroring the Phase 5 management surface — it rejects requests arriving
from internal tool-execution context.

### 5.2 Cron subset and placeholders

Five fields (minute hour day-of-month month day-of-week), numeric values,
`*`, `,` lists, and `/` steps. No names, no `L/W/#`, no seconds.
`next_fire_at` is computed at write time and after every fire; the parser
is pure and property-tested against a reference table of expressions.

Placeholder expansion happens at fire time, inside the fire transaction,
from the *scheduled* fire timestamp (not wall clock, so a catch-up fire
carries the date it was due): `{date}` → `YYYY-MM-DD` of the fire,
`{yesterday}` → the day before. Nothing else expands.

### 5.3 Firing in the worker

The due-schedule scan runs in the existing worker loop at P1 priority
gating: claimable only when no `/chat` request is active, never
preempting an interactive turn. The scan itself is cheap (one indexed
query on `next_fire_at <= now`); each due schedule fires per the §4.1
fire contract. `overlap_policy='skip'`: if any non-terminal task with
`origin='schedule:<id>'` exists, the fire is skipped with a
`schedule_skipped_overlap` event and `next_fire_at` still advances.
The global `max_fires_per_day` cap is enforced at fire time; a
cap-suppressed fire emits `schedule_capped` and advances.

### 5.4 Catch-up after downtime

On worker startup, after existing reconciliation: for each enabled
schedule with `next_fire_at` in the past, fire **at most one** instance
if the miss is within `catch_up_grace_s`, else skip with
`schedule_missed` and advance to the next future fire time. Bounded,
idempotent (§4.1), and evented — no thundering herd after a week of
downtime.

### 5.5 Unattended confirmation semantics

A scheduled task that reaches an action requiring confirmation parks in
`waiting_for_user`, exactly as today. Nothing is auto-confirmed. The
parked state, task completions, and failures surface through the existing
task API/CLI and the reminder stack's existing push relay — the push
carries only "task <name> awaiting input" / "task <name> finished"
metadata, never result content (per the recorded ntfy.sh exposure row).
Deadline expiry routes to the user unchanged. v1 proactivity is
therefore **read-and-report**: digests, checks, and reviews that end in
`finish.result` run unattended end-to-end; anything side-effecting waits
for a human.

### 5.6 Standing confirmations — EXCLUDED from v1 (recorded decision 1)

Not built, not migrated, not configurable. Recorded here is only the
shape a future amendment MUST take, so it cannot arrive as an
"interpretation": an operator-recorded grant on one schedule with exact
`tool_id`, an argument template every dispatch must match
field-for-field, the disclosure text a live confirmation would have
shown, `max_uses_per_fire = 1`, drift suspension when the tool's
registry row or disclosure changes, and a categorical exclusion of the
fire-and-forget class. Activation requires: ≥ 30 clean unattended fires
on record, an amendment to this file, a `DECISIONS.md` entry, and its
own `RISKS.md` row. Until then, auto-confirmation of any scheduled
action is a §9 stop line.

## 6. Milestones and Acceptance Criteria

### M22 — Governance (this document set; no code)

This file promoted from the design draft, the `DECISIONS.md` entry, the
three `RISKS.md` rows, and the `CLAUDE.md` amendments. Complete
2026-07-18.

### M23 — Templates, schedules, operator surface

Build: migration 0005, `store/schedules.py`, the cron subset,
API routes + `cli/schedule.py`.
Done when: mutation-audit atomicity is proven under crash injection;
context-sourced mutation attempts (hostile memory and tool-output
fixtures naming schedules or templates) are inert; internal
tool-execution context is rejected by every route; cron property tests
are green against the reference table; placeholder expansion matches
§5.2 including the catch-up case; everything is dormant with
`enabled=false` and zero shipped rows.

### M24 — Firing + recovery

Build: `schedule/fire.py`, worker integration, catch-up.
Done when: exactly-once firing is proven across the crash matrix
(before/after commit, mid-catch-up); overlap skip and cap suppression
emit their events and advance `next_fire_at`; a scripted end-to-end
digest task fires, runs on `llm/fake.py`, and lands `finish.result` with
`origin` recorded; P1 gating is shown to never delay an interactive
turn.

### M25 — Unattended semantics + scenario suite + posture report

Build: §5.5 surfacing, hostile scenario tests (context-sourced schedule
mutation, cap exhaustion, overlap races, downtime catch-up, an attempted
unattended confirmation), and a `PHASE6_GATES.md` generator in
`harness.eval` recording: fires without a matching audit event (must be
0), tasks with schedule origin exceeding template authority (0),
unattended confirmations (0, structurally), push-content leak scan (0).
Done when: all scenarios pass offline; the report is green; README
documents template/schedule setup; the §7 ledger has been reviewed
against current metrics with the outcome recorded.

Definition of done for the phase: M23–M25 green alongside the entire
prior suite, `ruff check` clean, zero new dependencies, and
`PHASE6_GATES.md` established as an ongoing posture record.

## 7. Relation to the Phase 4 Part II Ledger

Untouched. No §7 item is activated, amended, or superseded by this
phase; the sunset reviews continue at every phase gate, including
Phase 6's.

## 8. Risks

Recorded as three `RISKS.md` rows dated 2026-07-18: unattended
execution of defective templates (mitigated by no-new-authority,
park-by-default, caps, bounded budgets); the schedule store as a
task-origination surface (operator-surface-only writes, atomic audit,
context-authority prohibition — any unaudited mutation is a stop-line
incident); push metadata transiting ntfy.sh (same exposure row and
revisit conditions as reminders; content never leaves).

## 9. Stop Lines — MUST NOT Build

- Model-initiated schedule or template creation, mutation, enabling, or
  disabling, through any channel; no context content can do any of
  these.
- Task-created tasks — scheduled or not. Origination is operator-only.
- Event triggers of any kind: no file watchers, webhooks, inbox polling
  as triggers, or "when X happens" semantics. Cadence only.
- Auto-confirmation of any scheduled task action (§5.6 defines the only
  legal path to change this, and it is an amendment, not an
  interpretation).
- Egress or model calls performed by the firing machinery itself.
- Result content in any push notification.
- Unbounded catch-up; any fire without its audit event.

If any of these seems necessary to pass a test, the test is being
misread — re-read the milestone before writing code.
