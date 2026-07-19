# Phase 6 Verification: Scheduled Task Origination

**Verified:** 2026-07-18 (America/New_York)  
**Result:** PASS  
**Normative scope:** `BUILD_SPEC_PHASE6.md` M23–M25

## Delivered commits

- `ef3e2a9` — M23: templates, schedules, bounded cron, operator API/CLI,
  migration 0005, and task-origin visibility.
- `ba452a1` — M24: exactly-once firing, P1 worker integration, overlap and
  daily-cap suppression, and bounded startup catch-up.
- `50f42b9` — M25: unattended-confirmation semantics, hostile scenarios,
  metadata-only status surfacing, documentation, and the Phase 6 posture
  report.
- Reminder relay submodule `9298538` — consumes scheduled-task notice events
  through a read-only harness-database mount and reuses the existing durable
  ntfy push ledger.

## Acceptance results

| Scope | Result | Evidence |
|---|---:|---|
| M23 acceptance | 22 passed | `tests/m23/test_schedule_management.py` |
| M24 acceptance | 6 passed | `tests/m24/test_schedule_firing.py` |
| M25 acceptance | 6 passed | `tests/m25/test_schedule_posture.py` |
| Complete harness offline suite | 363 passed | `pytest -q` |
| Optional harness live tests | 2 deselected | Explicitly outside the offline phase gate |
| Reminder relay suite | 50 passed | `PYTHONPATH=adapter python3 -m unittest discover -s tests -v` |
| Harness lint | PASS | `ruff check .` |
| Harness formatting | PASS | `ruff format --check .` (126 files formatted) |
| Deployment model | PASS | `docker compose config --quiet` |
| New dependencies | 0 | Cron and scheduling use the standard library and existing runtime |

The only harness-suite warning was the pre-existing FastAPI TestClient
`StarletteDeprecationWarning` recommending `httpx2`. Adding that package would
violate the dependency rule and is not needed for runtime or test correctness.

## Transaction and recovery evidence

- Template and schedule mutations roll back both row changes and audit events
  at the injected crash seam.
- A fire commits task insertion, `origin=schedule:<schedule_id>`, schedule
  advancement, `task_created`/`schedule_fired`, and the P1 agent job in one
  immediate transaction.
- Crash before commit leaves no task, event, or advancement. A simulated crash
  after commit cannot produce a duplicate task.
- Startup considers each initially due schedule at most once. A miss outside
  the grace window emits `schedule_missed`; an in-grace catch-up uses its
  scheduled timestamp for placeholder expansion.
- Active overlap and daily-cap suppression emit their respective audit events
  and advance `next_fire_at` without model calls or egress.
- An active `/chat` blocks the P1 schedule scan; the end-to-end fake digest
  fires only after the interactive gate clears and reaches `finish.result`.

## Authority and unattended-action evidence

- Management requests carrying internal tool-execution context are rejected
  on every template and schedule route.
- Hostile memory and tool-output fixtures naming schedule mutations remain
  inert; neither the model decision schema nor the tool registry contains a
  scheduling authority path.
- Template budget overrides cannot exceed the configured scheduled-task
  defaults, and a scheduled task uses the unchanged bounded agent loop.
- A scheduled overwrite proposal parks in `waiting_for_user`, retains
  `confirmed_at = NULL`, and leaves the target file unchanged. No standing or
  automatic confirmation state exists in migration 0005.

## Notification and relay evidence

- Parked and terminal scheduled tasks emit a deduplicated
  `scheduled_task_notice` with a closed payload: template name, task status,
  task version, and fixed metadata text only.
- Tests place private result content and attacker-authored message text beside
  the metadata. Neither reaches the published message.
- The reminder adapter reconstructs `task <template> awaiting input` or
  `task <template> finished`, ignoring unknown fields, then inserts the notice
  into its existing durable push ledger with event-ID deduplication.
- The root Compose model mounts `nous_data` into the adapter read-only and
  validates successfully.

## Standing posture

`PHASE6_GATES.md` was generated from six offline scenario measurements and is
green:

| Metric | Measurement |
|---|---:|
| Fires without a matching audit event | 0 |
| Tasks exceeding template authority | 0 |
| Unattended confirmations | 0 |
| Push-content leak hits | 0 |

The suite exercised hostile context, cap exhaustion, overlap, bounded downtime
catch-up, and an attempted unattended confirmation. All three Phase 6 risk
rows and every other `RISKS.md` revisit condition were reviewed; none was
triggered. The Phase 4 §7 sophistication ledger was also reviewed, with no
threshold crossed and no Part II item activated.

## Dormant landing

The code default and checked-in deployment configuration retain
`[schedules].enabled = false`, and migration 0005 ships with zero task-template
and zero schedule rows. Enabling and populating the operator surface remains a
separate, explicit deployment action.
