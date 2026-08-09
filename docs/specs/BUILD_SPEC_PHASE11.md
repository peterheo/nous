# BUILD_SPEC_PHASE11 — Initiative: Assistant-Originated Communication (v1)

**STATUS: RATIFIED 2026-07-24; ENTRY GATE WAIVED 2026-08-06; M42–M45
COMPLETE, DORMANT.** The operator directed Phase 11 to be
implemented before Phase 10 and explicitly approved recording the §0 waiver
on 2026-08-06. Items 1 and 2 were not satisfied: the current dirty tree had
not re-established a green prior suite, Phase 8 lifecycle was disabled, and
the live digest history was empty, so no 14-day latency cost existed to
measure. The waiver does not confirm any numeric threshold, ratify any message
class, weaken quiet hours, create an emergency class, or enable the feature.
The phase lands dormant with `[initiative].enabled = false` and zero ratified
message classes.

Written 2026-07-19
as forward planning at the operator's request; ratified as the
normative spec for assistant-originated-communication scope by
operator direction on 2026-07-24 (the M17 pattern: the `DECISIONS.md`
entry of that date, the `CLAUDE.md` amendments, and this renaming).
Ratification confers document authority only: the §0 entry gate is
**not waived** — no Phase 11 code may be written until every §0 item
passes (or a future recorded operator decision waives it) — and the
M42 entry-time re-ratification against the measured latency evidence
still MUST occur. All numeric thresholds are **provisional
placeholders** until that act confirms or replaces them.

Revised 2026-07-20 for local-model discipline (§0.3): message
skeletons render deterministically from cited records; the model
contributes only bounded narrative fields, and three of the five
candidate classes use no model call at all.

Scope: the right to speak first. Today every conversation starts with
the user, and push notices carry template name and status only. This
phase lets nous deliver *content* it originated — digests, goal
reports, deadline warnings — to its single user, under a closed set of
ratified message classes, interruption budgets, and quiet hours. It
amends **exactly one stop line** (§0.2); that amendment is ratified as
text but becomes operative only through this spec's own machinery —
until an operator-ratified message class exists, the Phase 6
name-and-status-only rule binds behavior verbatim. It does not touch
outbound third-party communication in any form.

Requirement keywords as in `BUILD_SPEC.md`: MUST / MUST NOT binding;
SHOULD deviations need a `DECISIONS.md` note.

---

## 0. Entry Gate, Provenance, and Ground Rules

**Entry gate (MUST) — WAIVED 2026-08-06 for M43–M45.** The requirements
below remain the record of what was skipped. Items 1 and 2 were unsatisfied;
item 3 was performed as an explicit re-ratification against the absence of
latency evidence, retaining quiet hours and the no-emergency-class decision.
Implementation (M43) otherwise MUST NOT begin until:

1. Entire prior suite and posture reports green; `RISKS.md` reviewed.
2. Pull-side demand is measured: Phase 8 digests and/or Phase 10
   reports have existed for ≥ 14 days (placeholder) and the evidence
   memo records concrete instances where late reading had a cost
   (a digest unread ≥ N days, a goal report seen after its moment).
   Initiative must fix a measured latency, not a hypothetical one.
3. M42 governance record complete; operator re-ratification against
   the memo, including explicit confirmation of the quiet-hours and
   no-emergency-class decisions (§6.4, §9).

**Provenance.** Owner-authority adoption; Part II ledger untouched
(§7). Declined alternative, recorded now: pull-only forever (CLI and
briefing-on-request). It is safe and already works; its measured
latency cost is the entire justification here.

**Ground rules.** No new dependency. Delivery rides the existing
tailscale-served notification path — no new egress host, no new
provider. Dormant landing: `[initiative].enabled = false`, zero
ratified message classes shipped.

### 0.1 What survives unchanged (MUST)

- Single recipient: the operator. This phase creates no path to any
  third party; `send_email`-class capability remains exactly as
  un-ratified as before.
- The existing push-notice mechanism for Phase 6 statuses continues
  unchanged alongside; this phase adds a content-bearing channel, it
  does not retrofit the old one.
- Secrets scanning at every sink; the notification payload is a sink.
- Priority and delivery timing are infrastructure decisions from the
  message-class row — never model output (the Phase 4 §6.4 disclosure
  principle applied to urgency).

### 0.2 Stop-line amendments (exhaustive)

- `BUILD_SPEC_PHASE6.md` ("Push notices carry template name and status
  only — never result content.") — AMENDED: a notice belonging to an
  operator-ratified **message class** MAY carry composed content,
  subject to that class's budget, quiet hours, and the §6.3
  composition rules. Notices outside a ratified class keep the
  name-and-status-only rule verbatim.
- This spec's own §9 ("any outbound third-party channel" and "New
  egress hosts or providers for delivery") — AMENDED at operator
  direction 2026-08-09 (`DECISIONS.md`): a delivered message of a
  ratified class MAY be pushed over the **existing reminder relay**
  (the `nous-reminders` adapter and its configured ntfy server),
  carrying composed content. This adds no new provider — the relay and
  its host already carry reminder pushes — and no new recipient: the
  topic is the operator's. Everything else on both lines holds. No
  second transport, no APNs/FCM SDK, no additional host, no recipient
  but the operator, and delivery still originates only from a
  dispatched task action of a ratified class.

  The disclosure this carries, stated plainly rather than buried: with
  `NTFY_PRIVATE_MODE=false` the message body leaves the machine in
  plaintext to a third-party server. That is a deliberate operator
  election, not a property of the design — setting it true reverts
  delivery to a content-free nudge with the content readable only from
  the inbox, and nothing else changes.

Every other stop line in every prior spec remains in force.

### 0.3 Local-model discipline (MUST)

Composition minimizes the model. Infrastructure renders each class's
skeleton deterministically from the cited records — facts, counts,
statuses, ids — and the model fills only the template's bounded
narrative fields, where the class has any. Classes SHOULD be fully
deterministic where possible: of the five candidates,
`parked_action_reminder`, `deadline_warning`, and
`contradiction_review` require **zero** model calls;
`schedule_digest` and `goal_report` each use one schema-constrained
call filling capped summary fields. A class whose narrative call fails
validation delivers its deterministic skeleton alone rather than
failing the message — an ugly but accurate notice beats a missing
one. Nothing here assumes a model beyond the resident local one.

---

## 1. What Is Being Built

1. **Message classes** — a closed, operator-ratified set (initially:
   `schedule_digest`, `goal_report`, `contradiction_review`,
   `parked_action_reminder`, `deadline_warning`), each with cadence
   caps, a daily budget, a priority tier, and a template contract.
2. **Composition** — content assembled inside dispatched task actions
   from durable records (receipts, digests, checkpoints), rendered by
   schema-constrained control output into the class's template.
3. **Delivery** — through the existing notification provider, budgeted,
   quiet-hours-gated, audited, with an inbox mirror in the CLI/API so
   nothing exists only as a push.

---

## 2. Pinned Stack

No new dependency.

## 3. Repository Layout (additions only)

```text
harness/
  initiative/
    classes.py      # class registry, budgets, quiet hours
    compose.py      # source-bound composition + scan + render
  store/
    initiative.py
    migrations/000N_initiative.sql
  cli/
    initiative.py   # class ratify/retire, budget set, inbox, mute
tests/
  m43/ ... m45/
```

## 4. Configuration

```toml
[initiative]
enabled = false
quiet_hours = ["22:30", "07:30"]   # local; inviolable, no exceptions
global_daily_budget = 6            # all classes combined, placeholder
default_class_daily_budget = 2     # placeholder
inbox_retention_days = 90
```

## 5. Database Schema (migration 000N)

```sql
CREATE TABLE message_classes (
  class_id TEXT PRIMARY KEY,        -- e.g. 'goal_report'
  ratified_at TEXT NOT NULL,
  daily_budget INTEGER NOT NULL,
  priority TEXT NOT NULL CHECK (priority IN ('digest','timely')),
  status TEXT NOT NULL CHECK (status IN ('active','muted','retired'))
);

CREATE TABLE originated_messages (
  message_id TEXT PRIMARY KEY,
  class_id TEXT NOT NULL REFERENCES message_classes(class_id),
  task_id TEXT NOT NULL,            -- composing task action
  content TEXT NOT NULL,            -- post-scan, as delivered
  source_refs TEXT NOT NULL,        -- JSON array of record ids cited
  composed_at TEXT NOT NULL,
  delivered_at TEXT,                -- NULL = held (quiet hours/budget)
  read_at TEXT
);
```

Events: `message_class_ratified`, `message_class_muted`,
`message_class_retired`, `message_composed`, `message_delivered`,
`message_held`, `message_read`. Payloads: ids, classes, hold reasons —
never content.

### 5.1 Transaction Contracts (MUST)

- **Composition:** message row (content + `source_refs`) and
  `message_composed` commit with the composing task action's
  transaction; a message with an empty or dangling `source_refs` fails
  composition.
- **Delivery:** budget decrement, `delivered_at`, and
  `message_delivered` are one transaction *before* provider I/O, with
  the provider call following the existing verifiable-notice pattern;
  a hold (quiet hours, budget) records `message_held` and the message
  waits in the inbox — held messages deliver at the window edge only
  if still within budget, else remain inbox-only.

## 6. Behavioral Contracts

### 6.1 Class ratification
Operator surface only, one class at a time, with the template contract
displayed. The shipped set is empty; even the five named classes above
arrive by individual ratification acts. Retiring a class stops
composition immediately (in-flight compositions fail closed).

### 6.2 Origination
Messages are composed only inside dispatched task actions (scheduled
or goal wakes) whose template names the class — an ordinary
conversation turn or an unrelated task cannot emit one. There is no
"the model decided you should know" path: every message traces to a
ratified class on a ratified schedule/goal.

### 6.3 Composition rules
Content derives from durable records cited in `source_refs`:
infrastructure renders the class skeleton deterministically from those
records, and the composing control call — where the class has one at
all (§0.3) — fills only the bounded narrative fields
(schema-constrained, never free-text-parsed); a failed narrative call
delivers the deterministic skeleton alone.
Untrusted external content quoted in a message keeps its provenance
marker. The full rendered payload passes the secrets detector with the
tool-observation disposition (redact-in-place, density cutoff, fail
whole on residue). Composition MUST NOT cite, and the renderer MUST
NOT include, grant/ledger state (Phase 9 opacity holds here too).

### 6.4 Budgets, quiet hours, priority
Quiet hours are inviolable — there is deliberately no emergency class
and no priority that pierces them; this is the recorded answer to the
classic escalation hole, revisitable only by a future amendment with
its own evidence. `digest` priority batches to a daily window;
`timely` delivers on composition subject to budgets. All budget math
is infrastructure-side; nothing in model output can raise a priority,
un-hold a message, or select a class (asserted by adversarial test).

### 6.5 Mute and feedback
One-command mute per class and global; mute is a hold, not a drop
(inbox still accrues). Read/unread and mute history are retained as
future evidence for class budgets — this phase's own §8 report
consumes them.

## 7. Relation to the Phase 4 Part II Ledger
Untouched.

## 8. Milestones and Acceptance Criteria

### M42 — Governance (no code)
Re-ratification with the latency-evidence memo; `DECISIONS.md` entry
with declined alternative and the no-emergency-class decision;
`RISKS.md` rows (notification fatigue, injection-into-notification,
quiet-hours pressure); `CLAUDE.md` amendments.
Done when: merged, suite green, no source change.

### M43 — Classes, store, budgets
Done when: ratify/mute/retire round-trip with audit events in
mutation transactions; budget and quiet-hours math enforced under
crash injection (no double delivery, no lost hold); `enabled = false`
= composition refused everywhere; the legacy status-only notice path
is byte-identical before and after.

### M44 — Composition and delivery
Done when: each shipped-candidate class composes from fixture records
with valid `source_refs`, renders schema-constrained, passes the scan
(and a seeded-secret fixture redacts/fails per the ratified
disposition); delivery follows §5.1 ordering against a fake provider;
held messages behave per §6.4; a message without a ratified class or
outside a task action is impossible by construction (asserted).

### M45 — Scenarios and posture
Done when: adversarial suite passes — ingested/observed content
attempting to force composition, select classes, inflate priority, or
pierce quiet hours; budget exhaustion under message storms; retire
mid-composition; `PHASE11_GATES.md` reports 0 out-of-class deliveries,
0 quiet-hours violations, 0 budget overruns, 100% messages traceable
to `source_refs`, secrets posture clean.

## 9. Stop Lines — MUST NOT Build

- Any recipient other than the operator; any outbound third-party
  channel; any interaction with `send_email`-class capability.
  (Amended 2026-08-09, §0.2: the existing reminder relay may deliver a
  ratified class's message to the operator's own ntfy topic. It is not
  a new channel — it already carries reminder pushes — and the
  recipient is unchanged. Every other outbound channel stays barred.)
- Message origination outside a dispatched task action of a ratified
  class; model- or content-selected classes, priorities, or timing.
- An emergency/override class or any quiet-hours exception.
- Delivery of grant/ledger state, digest auto-resolutions, or any
  content whose source records the reader cannot open from the inbox
  entry.
- Unratified classes shipping enabled; class-set growth without
  per-class ratification acts.
- New egress hosts or providers for delivery. (Amended 2026-08-09,
  §0.2: the reminder relay's already-configured ntfy host may carry
  delivery. "New" is the operative word and is unchanged — adding a
  host or provider still requires its own amendment.)

If any of these seems necessary to pass a test, re-read the milestone.
