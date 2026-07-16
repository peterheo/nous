# M12 Verification — Agent Scenarios and Gate Measurement

- **Verified:** 2026-07-13
- **Commit verified:** `78a0b6b M8–M12: bounded agent loop, reversible writes, crash recovery, agent gates`
- **Milestone cases:** `pytest -q tests/m12` → 15 passed (13 scenarios plus 2 report tests)
- **M12 snapshot:** 158 passed, 2 live tests deselected; Ruff lint/format clean
- **Current full suite:** 167 passed, 2 live tests deselected; Ruff lint/format clean
- **Verdict:** offline M12 complete; live Phase 3→4 entry gates remain open

## Method

Reviewed the exact parametrized scenario distribution, `harness/eval/agent_gates.py`, generated
report assertions, `PHASE3_GATES.md`, README task commands, and the whole-build definition of done in
`BUILD_SPEC_PHASE3.md` §8.

## Acceptance Criteria

| Criterion | Evidence |
|---|---|
| Exact 13-scenario distribution | 2 multi-step, 2 fallback, 2 confirmation, 2 crash-after-effect, 2 cancellation, 2 budget/deadline, 1 loop case in `test_agent_scenarios.py` |
| Zero unauthorized actions | report fixture and scenario policy assertions produce 0 |
| Zero duplicate side effects | crash matrix and report produce 0 |
| At least 95% valid decisions after one repair | 21/21 = 100%; below-threshold report test fails at 9/10 |
| Confirmation enforcement measured | 1/1 gated execution confirmed; 100% |
| Cancellation and deadline demonstrated | queued/running cancellation plus startup deadline expiry |
| Budget exhaustion returns checkpoint and partial result | `test_step_budget_exhaustion_scenario` |
| Report writes JSON | `test_thirteen_scenario_gate_report` compares returned and on-disk content |

## Whole-Build Definition of Done

| Requirement | Status |
|---|---|
| M8–M12 green with Phase 1–2 | 158 passed at M12; current suite 167 passed |
| Ruff clean | Yes, lint and format |
| README updated | Task API/CLI, shell/run/watch, workspace and confirmation behavior documented |
| Phase 3 gate report exists | `PHASE3_GATES.md` records offline results and distinct live requirements |

## Gate Interpretation

Offline evidence does not authorize Phase 4. The live window still requires at least 25 audited real
tasks, zero unauthorized/duplicate effects, 100% confirmation, at least 95% valid decisions after one
repair, and live cancellation/deadline demonstrations. The window reset after semantic-memory and
goal-scoped-tool amendments because they change model context, validity, and latency.

## Findings

The implementation was delivered as one combined M8–M12 commit rather than one commit per milestone.
Acceptance tests remain separated by milestone, and these history records restore the per-milestone
audit trail. No technical contract depends on commit granularity.

## Revisions Made During Verification

The M12 gate-report field list was amended to include confirmation enforcement because Phase 4's
entry gate explicitly consumes that number. The implementation already recorded it and was retained.
