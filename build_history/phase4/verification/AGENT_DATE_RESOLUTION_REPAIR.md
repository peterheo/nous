# Agent Date Resolution Repair Verification

- **Verified:** 2026-07-17
- **Trigger:** live task `task_367c5437` (and prior attempt `task_ab34c21e`)
- **Focused suites:** `pytest -q tests/m3 tests/m9 tests/m12` → 73 passed
- **Full offline Python suite:** 256 passed, 2 live tests deselected
- **Ruff lint and format:** 99 files clean
- **Live replay:** pending — requires a service restart to load the amended schema and tools
- **Verdict:** both defects reproduced and closed offline; live reminder retry ready

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Exact fatal failure reproduced | regression validates a `complete_step` carrying the observed stray `result` and proves it is accepted with the field dropped |
| Finish tolerance | finish with stray `message`/`step_id` normalizes to exactly `{decision, result}` |
| Result boundary preserved | terminal transition still reads only the validated finish `result`; meta-summary and empty-result rejections unchanged |
| Weekday visibility | `get_current_time` and `add_duration` outputs carry the correct day name (`+5 days` from a Friday reports `Wednesday`) |
| Live goal computable in one call | `next_occurrence` on the exact live base timestamp with `14:00`/`Friday` returns `2026-07-24T14:00:00-04:00` — the correct next Friday, microseconds zeroed |
| Same-day and no-weekday cases | later-today, tomorrow-rollover, and `HH:MM:SS` variants covered |
| Bounded inputs | naive/invalid timestamps, `2pm`, `25:00`, and misspelled weekdays raise before any work |
| Tool list integrity | registry and planning-prompt tests updated to the eight-tool read-only list including `next_occurrence` |

The reminder path itself (confirmation, disclosure, idempotent adapter) is unchanged and was
proven live by `task_784eb0d0`; this repair only fixes the decision contract and the date
arithmetic that prevented reaching it.
