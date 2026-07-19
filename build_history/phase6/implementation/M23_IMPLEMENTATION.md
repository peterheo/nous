# M23 Implementation: Templates, Schedules, and Operator Surface

## Purpose

M23 establishes the only authority-bearing surface for scheduled task
origination. It does not fire tasks; that remains M24 scope.

## Implementation

- Migration `0005_schedules.sql` adds `task_templates`, `schedules`, the due
  schedule index, and queryable `tasks.origin`. It deliberately contains no
  standing-confirmation state and ships with zero template/schedule rows.
- `harness.store.schedules` owns all template and schedule SQL. Each mutation
  and its audit event share one immediate SQLite transaction, with injection
  seams used to prove rollback. Template budget overrides are a strict subset
  of and no greater than configured scheduled-task defaults.
- `harness.schedule.cron` implements the dependency-free five-field UTC cron
  subset: numeric values, wildcards, lists, and steps. It uses ordinary cron
  day-of-month/day-of-week OR semantics and a bounded five-year search.
- Placeholder expansion recognizes only `{date}` and `{yesterday}`, using the
  scheduled UTC fire timestamp; unknown braces remain literal.
- The authenticated `/template` and `/schedule` API plus
  `harness.cli.schedule` provide operator CRUD and enable/disable operations.
  The master switch defaults off, every route rejects internal tool-execution
  context, secret-bearing payloads are rejected, and enabled schedules block
  template removal.

## Verification

The 22 M23 acceptance tests cover migration/config dormancy, the cron reference
table and rejected syntax, scheduled-time placeholder behavior, transaction
rollback, API/CLI CRUD, budget ceilings, live-schedule deletion guards, every
management route's execution-context guard, and inert hostile memory/tool
output. The complete offline suite passes with two optional live tests
deselected; Ruff lint and format are clean.
