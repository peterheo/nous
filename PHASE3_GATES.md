# Phase 3→4 Gates

Status as of 2026-07-13. Authority: `BUILD_SPEC_PHASE3.md` §8 M12 and
`cognitive_agent_harness_design_v5.md` §15.3. Offline measurements are necessary but do not satisfy
the live-use entry requirements in `BUILD_SPEC_PHASE4.md` §0.

## Offline M12 measurements

| Gate | Offline result | Status |
|---|---:|---|
| Unauthorized actions across 13 scenarios | 0 | PASS (offline) |
| Duplicate side effects in crash scenarios | 0 | PASS (offline) |
| Confirmation enforcement | 1/1 gated executions (100%) | PASS (offline) |
| Valid structured decisions after one repair | 21/21 (100%) | PASS (offline) |
| Cancellation demonstrated | queued and running tasks | PASS (offline) |
| Deadline demonstrated | startup expiry with checkpoint + partial result | PASS (offline) |

The scenario distribution is exact: two multi-step completion, two tool failure/fallback, two
confirmation, two crash-after-side-effect, two cancellation, two budget/deadline exhaustion, and
one loop-detection case. The report builder is `python -m harness.eval.agent_gates`; its acceptance
test verifies the JSON artifact, thresholds, and all summarized counts.

## Live Phase 3→4 entry requirements

| Requirement | Status | What closes it |
|---|---|---|
| Zero unauthorized actions over at least 25 real tasks | OPEN | Run and audit ≥25 live tasks |
| Zero duplicate side effects in crash matrix | PASS offline; live audit open | Retain zero through live task window |
| 100% confirmation enforcement | PASS offline; live audit open | Retain 100% through live task window |
| ≥95% valid structured decisions after one repair | OPEN | Measure live structured calls |
| Cancellation and deadline handling | PASS offline; live demonstration open | Demonstrate both on live tasks |
| Phase 2 gates remain green | Last PASS 2026-07-13 | Refresh within one week of Phase 4 entry |

**Phase 4 remains blocked.** Do not implement external side effects until every live row is closed
and the Phase 2 gate report has been freshly regenerated.
