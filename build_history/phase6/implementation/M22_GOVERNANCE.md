# M22 Governance: Scheduled Task Origination Specified, Nothing Built

*Backfilled 2026-07-19 from commit `a9a4361`, the `DECISIONS.md` Phase 6
entry, and `PROGRESS.md` — M22 was recorded hours before the build_history
rule existed; this closes the symmetry gap with M17/M26.*

## Purpose

M22 records the deliberate authority decision to adopt scheduled task
origination — operator-ratified templates fired by cron schedules through
the worker — before any code, in the M17 pattern.

## What was recorded

- `BUILD_SPEC_PHASE6.md`, promoted from the design draft: exactly one
  stop-line amendment in §0.2 (the Phase 3 autonomous-task-creation bullet,
  relaxed only for schedules and templates stored in the database and
  mutated solely through the authenticated operator surface with atomic
  audit; model-initiated scheduling and task-created tasks remain forbidden
  in full).
- Three §0.3 recorded decisions, adopting the draft's recommendations:
  standing confirmations excluded from v1 (scheduled tasks are
  read-and-report; §5.6 defines the only amendment path — ≥ 30 clean
  unattended fires, spec amendment, own risk row); global fire cap 12/day;
  `{date}`/`{yesterday}` placeholders only, expanded from the scheduled
  fire timestamp.
- The `DECISIONS.md` entry, three `RISKS.md` rows (unattended execution,
  schedule store as origination surface, push metadata exposure), and the
  `CLAUDE.md` authority-order and workflow amendments.
- A chronology note in the spec itself: M22 was recorded 2026-07-18 while
  Phase 5 implementation was completing in parallel the same day;
  per-phase ordering constraints were unaffected, and the M23 entry gate
  (Phase 5 fully built, M21 posture green) was satisfied when M21 landed
  later that day.

## Definition of Done

No source file changed. The phase landed dormant by spec
(`[schedules].enabled = false`, zero shipped template and schedule rows);
M23–M25 followed under the entry gate and are recorded in their own files.
