# Agent Result Boundary Repair Verification

- **Verified:** 2026-07-17
- **Trigger:** live task `task_3742b07b`
- **Focused result-boundary regression:** passed
- **Original full offline Python suite:** 224 passed, 2 live tests deselected
- **Post-M16 length-gate regression:** 8 passed
- **Post-M16 full offline Python suite:** 232 passed, 2 live tests deselected
- **Ruff lint and format:** 99 files clean
- **Live replay:** `task_1358c532` completed with a substantive answer in 2 decisions
- **Verdict:** internal decisions no longer substitute for the user-facing result

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Exact failure reproduced | regression first returns the observed “Provided strategic advice…” form |
| Internal summary refused | validator emits `finish_result_meta_summary` |
| Length boundary pinned | flagged 300-character results are rejected; 301-character results pass |
| Legitimate prose retained | long answers beginning “Created,” “Listed,” and “Completed” pass |
| Bounded repair | existing second structured-output attempt supplies the concrete answer |
| Requested deliverables retained | persisted result contains both strategic advice and the actual draft reply |
| Decision isolation | terminal transition reads only `decision["result"]` |
| Legacy ambiguity removed | finish `summary` and finish `message` are outside the accepted contract |
| Tool results remain substantive | read scenario reports observed file content rather than “read successfully” |

The replay used the same Blend hiring-manager request as the failed interaction. The persisted result
contains four concrete recommendations, an email draft ready to send, and explicit follow-up timing.
No `invalid_decision_output` event was needed: the revised schema and completion instruction produced
the substantive answer on the first finish attempt. The task made no tool call or external mutation.
