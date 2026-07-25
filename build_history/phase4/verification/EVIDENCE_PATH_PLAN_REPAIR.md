# Verification: conjoined evidence path plan repair

## Offline

Acceptance tests written before the change and confirmed failing first
(`KeyError: 'requirement'` on the missing-evidence detail; `assert 'exactly one'
in instruction`).

`tests/m14/test_reminder_plan_repair.py`
- `test_conjoined_evidence_rejection_asks_for_one_path_per_criterion` — the
  `P2_EVIDENCE_PATH` detail for the exact live string names the one-path rule
  and says the second fact belongs in a separate criterion.
- `test_missing_evidence_rejection_is_actionable` — `P2_EVIDENCE_REQUIRED` no
  longer carries an empty detail.
- `test_plan_instruction_requires_one_evidence_path_per_criterion` — the
  planner prompt states the rule up front.

The pre-existing `test_plan_repairs_invalid_receipt_evidence_path` already
parametrized the conjunction case and still passes: the validator's behavior is
unchanged, which is what this repair intends.

Full offline suite: **623 passed, 2 deselected** in 12.33s. `ruff check .`
clean; `ruff format --check .` reports 212 files formatted.

## Live

The decisive check. Drove the real `plan.produce` path against the live
generation server with the actual `heartbeat` goal
(`template_13902146`) and its budget overrides
(`max_steps 4 / max_tool_calls 2 / max_plan_revisions 1`):

```
PLAN COMMITTED, version 1
  seq1 tools=['get_current_time']
    [observational] 'Tool call succeeded' evidence='latest.ok'
    [observational] 'ISO 8601 timestamp is returned' evidence='latest.output.iso8601'
    [observational] 'Weekday name is returned' evidence='latest.output.weekday'
plan_rejected events: none
```

The model now splits the two facts into separate criteria on the **first**
attempt, each with exactly one resolvable path, and consumes no plan revision.
This is the same goal, model and instruction pipeline that produced
`"latest.output.iso8601 and latest.output.weekday"` at 09:00.

## Not covered

An actual unattended fire. The next `schedule_22d4668e` firing is
2026-07-25T21:00Z; whether it completes end-to-end — and so whether the Phase 9
§0 item 2 clock starts counting — is observable only then. Planning was the
failure point and planning is fixed; step execution for this template calls one
ungated, side-effect-free local tool.
