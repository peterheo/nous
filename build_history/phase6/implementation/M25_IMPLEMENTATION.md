# M25 Implementation: Unattended Semantics and Phase 6 Posture

## Purpose

M25 proves that scheduled origination adds cadence but no unattended action
authority, closes the metadata surfacing path, and establishes the ongoing
Phase 6 posture report.

## Implementation

- After each scheduled agent step, the worker asks the schedule store to
  surface parked or terminal status. `scheduled_task_notice` is a deduplicated,
  metadata-only relay event whose closed payload contains template name, task
  status/version, and fixed text. It cannot contain goal, result, arguments,
  receipts, or tool output.
- The included reminder adapter reads those events from the harness database
  through a read-only shared-volume mount, reconstructs the fixed text instead
  of trusting event-authored message content, and inserts it into the existing
  durable ntfy push ledger with event-ID deduplication and a durable cursor.
- Scheduled tasks continue through the unchanged action dispatcher. A proposed
  overwrite or always-confirm external action enters `waiting_for_user` with
  `confirmed_at` unset; no schedule, template, config, model decision, or tool
  registration can grant confirmation.
- `harness.eval.schedule_gates` aggregates the hostile Phase 6 scenario fixture
  and generates `PHASE6_GATES.md`. The gate refuses to pass unless all five
  hostile scenario classes were exercised and all four violation metrics are
  zero.
- README documents dormant enablement, UTC cron syntax, placeholders, budget
  and catch-up bounds, operator CLI workflows, origin visibility, and manual
  confirmation behavior.

## Scenario and Risk Review

The suite covers hostile context-sourced mutation (M23), cap exhaustion and
overlap suppression (M24), crash-safe downtime catch-up (M24), and an attempted
unattended overwrite (M25). The three Phase 6 risk rows were reviewed and now
point to the green gate. Every remaining `RISKS.md` row was reviewed; none of
its incident or measurement revisit conditions was newly met. The Phase 4 §7
sophistication ledger was also reviewed, with no trigger crossed and no Part II
item activated.

## Posture

`PHASE6_GATES.md`: PASS — zero fires without matching audit, zero scheduled
tasks exceeding template authority, zero unattended confirmations, and zero
notification-content leaks. The full offline suite and final counts are
recorded in `PROGRESS.md` (363 pass); the reminder adapter's 50-test suite also passes,
and two optional harness live tests remain explicitly excluded.
