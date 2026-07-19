# M24 Implementation: Exactly-Once Firing and Recovery

## Purpose

M24 turns enabled, operator-ratified schedules into ordinary durable agent
tasks without giving the scheduler any model, egress, or action authority.

## Implementation

- `harness.schedule.fire` scans one due schedule at a time during normal
  worker operation and snapshots the initially due set during startup, so
  each schedule receives at most one catch-up consideration.
- `harness.store.schedules.process_fire` owns the fire transaction. A
  successful fire inserts a task with `origin=schedule:<id>`, expands the two
  placeholders from the scheduled UTC timestamp, snapshots bounded budgets,
  advances `last_fired_at`/`next_fire_at`, appends `task_created` and
  `schedule_fired`, and enqueues the P1 agent job in one immediate transaction.
- The uniqueness probe keys on `(schedule_id, scheduled_fire_time)` inside the
  same transaction. Crash before commit leaves no task/event/advance; crash
  after commit observes the advanced schedule and cannot duplicate the task.
- Startup misses older than the grace period, overlap with any non-terminal
  task of the same origin, and global daily-cap exhaustion emit their distinct
  metadata-only events and advance directly to the next future fire.
- The worker checks schedules only while `ActivityTracker.can_run_p1()` is
  true. A due schedule therefore never preempts an active `/chat`, while its
  resulting task uses the unchanged bounded agent loop.

## Verification

Six M24 acceptance tests exercise before/after-commit crashes, mid-catch-up
rollback and retry, one-fire startup bounds, old-miss suppression, overlap and
cap advancement, disabled-master behavior, and a scripted digest that fires
and reaches `finish.result` on `FakeLLM` with its origin exposed. The P1 test
holds an interactive chat active and proves neither task creation nor a model
call occurs until it clears. The full 357-test offline suite passes with two
optional live tests deselected; Ruff lint and format are clean.
