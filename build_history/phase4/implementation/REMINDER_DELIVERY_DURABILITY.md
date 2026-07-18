# Reminder Delivery Durability — Implementation (Post-M16 Repair Plan Part C)

- **Date:** 2026-07-18
- **Governance:** post-M16 corrective/reliability work per
  `build_history/phase4/planning/POST_M16_REPAIR_PLAN.md` Part C. Not M17 and not a Phase 4
  Part II activation; the missed-reminder auditor was deferred adapter-side reliability work in
  the Vikunja pilot record and needs no §7 metric trigger.
- **Where:** the independent `nous-reminders` submodule (`deploy/nous-reminders`), commit
  `efaf471` ("Add missed reminder delivery recovery"), stdlib-only per that repository's
  convention. The main repository changes are records only (this pair, `RISKS.md`,
  `PROGRESS.md`, submodule pin).

## Problem

Vikunja v2.3.0 runs its reminder cron once per minute and selects only reminders due in the
current window; it never scans an overdue interval after startup. A reminder that falls due
while Vikunja is down is durably *created* but silently never *delivered*. The pilot also left
an unexplained miss of one UI-created reminder after a restart, and backup restore had never
been exercised.

## What was built (Part C items 1–4)

### C.1 — Ledger due-time columns

`reminder_ledger` now persists `title` and the normalized UTC `remind_at` per reminder, added
by an in-place migration (`Ledger._initialize` issues `ALTER TABLE … ADD COLUMN` when the
columns are absent). Pre-migration rows keep NULLs and are excluded from auditing by the
`remind_at IS NOT NULL` predicate — they predate the auditor and have already been reconciled.
The migration is covered by `test_existing_ledger_schema_is_migrated_with_due_time_columns`.

### C.2 — Missed-delivery auditor (heartbeat coverage)

`DeliveryAuditor.run_once` executes every `REMINDER_AUDIT_INTERVAL_SECONDS` (default 60) on a
daemon thread started by `main()` and stopped via `threading.Event` on shutdown:

1. Poll Vikunja `GET /health` (schema-independent); on HTTP 200, insert the current UTC minute
   into `health_coverage` (`INSERT … ON CONFLICT DO NOTHING`).
2. Select completed ledger entries whose `remind_at` is more than the grace period
   (`REMINDER_AUDIT_GRACE_SECONDS`, default 180) past due, that have no audit row yet, and
   whose due minute is **absent** from `health_coverage` — a due minute the heartbeat never
   covered is a suspected miss. Each gets a durable `reminder_audit` row
   (`INSERT OR IGNORE`, status `suspected`) before any recovery mutation.
3. For every suspected row, attempt recovery (below); `UpstreamError` leaves the row
   `suspected` for the next sweep, so detection during downtime converges to recovery once
   Vikunja returns.

The stronger alternative — reading Vikunja's SQLite `notifications` table — was deferred as it
couples to upstream schema; recorded as accepted residual risk in `RISKS.md`.

### C.3 — Audit surface and idempotent re-fire

- `GET /audit` (and the Tailscale-stripped `/reminders/audit`) is bearer-protected and returns
  `suspected_misses` and `recovered_misses` with detection/recovery timestamps and the
  recovery task ID.
- `scripts/check.sh` now calls the audit endpoint and exits non-zero when
  `suspected_misses` is non-empty.
- Recovery creates one Vikunja task titled `MISSED: <original title>` due one minute out,
  carrying a *recovery* marker `<!-- nous-reminder-recovery:v1:sha256(key) -->` distinct from
  the creation marker. The auditor reconciles by that marker before creating (find-by-marker →
  reuse), and `reminder_audit` flips to `recovered` only after a task ID is in hand — a crash
  or ambiguous response between create and ledger update is re-reconciled by marker on the
  next sweep, so re-fire is exactly-once.

### C.4 — Restore drill script

`scripts/restore.sh` restores a named ledger backup from `backups/` to a temporary path inside
the adapter container, runs `PRAGMA integrity_check`, compares `reminder_ledger` row counts
against the source, and deletes the temporary copy. It mutates nothing in place.

## Tests

`tests/test_adapter.py` grew to 19 cases (all passing offline via
`PYTHONPATH=adapter python3 -m unittest discover -s tests`), including the three
clock-injected auditor arcs required by the plan:

- `test_due_during_downtime_is_flagged_and_refired_once` — uncovered due minute → one audit
  row, one recovery task, replay does not duplicate;
- `test_due_while_health_minute_is_covered_is_untouched` — covered due minute → no audit row;
- `test_ambiguous_recovery_create_is_reconciled_without_duplicate` — crash/ambiguity between
  recovery create and ledger completion → marker reconciliation, no second `MISSED:` task;

plus the ledger schema migration case and the audit endpoint auth/shape case
(`test_audit_endpoint_is_authenticated_and_lists_suspected_misses`).

## Configuration

`compose.yaml` passes `REMINDER_AUDIT_GRACE_SECONDS` (180) and
`REMINDER_AUDIT_INTERVAL_SECONDS` (60) with `.env.example` documenting both. Config validation
rejects non-positive values.

## Live verification, restore drill, and anomaly closure

Recorded separately in
`build_history/phase4/verification/REMINDER_DELIVERY_DURABILITY.md`.
