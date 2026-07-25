# Repair: conjoined evidence paths killed the heartbeat at planning

## Symptom

`task_af4d4db8` (2026-07-25 09:00), the first fire of the `heartbeat` schedule
registered to start the Phase 9 §0 item 2 clock, failed before running a single
step:

```
09:00:11 plan_rejected  {"rule_id": "P2_EVIDENCE_PATH",
                         "invalid_evidence": "latest.output.iso8601 and latest.output.weekday"}
09:00:21 plan_rejected  {"rule_id": "P2_EVIDENCE_REQUIRED"}
09:00:21 task_transition {"from": "planning", "to": "failed"}
```

The gate clock stood at 0 clean fires of 1, and every subsequent fire would have
failed identically.

## Cause

Two independent gaps, one per rejection.

**The first plan.** The heartbeat goal asks the model to "state the returned
timestamp and weekday", and `_OBSERVATION_GUIDANCE` offered
`latest.output.iso8601` and `latest.output.result` as examples without ever
saying how many paths a criterion may hold. The planner conjoined two of them
into one string. `_EVIDENCE_PATH` correctly rejects that — the validator was
never wrong — but the rejection detail described only the *field syntax*
(`latest.ok` / `latest.output.<field>`), which the model had already got right.
Nothing told it the problem was the conjunction.

**The retry.** `PlanRejected("P2_EVIDENCE_REQUIRED")` carried no detail at all,
so when the planner overcorrected by deleting the evidence field, the repair
prompt read literally `rejected by P2_EVIDENCE_REQUIRED: {}`. Having just been
told its evidence was wrong and now told nothing, it had no way back.

## Change

Guidance and rejection details only; the validator's accept/reject behavior is
unchanged.

- `_OBSERVATION_GUIDANCE`: states that each criterion carries exactly one path,
  never joined with "and" or a comma, and that verifying two fields means
  writing two criteria.
- `P2_EVIDENCE_PATH` detail: adds the one-path rule, says where the second fact
  goes, and says to correct the evidence rather than remove it.
- `P2_EVIDENCE_REQUIRED`: gains a detail naming what an observational criterion
  needs, repeating "keep the criterion and correct its evidence", and pointing
  at asserted verification for the genuinely unobservable case.

## Notable choices

**Guidance, not a looser grammar.** The alternative was to accept a list of
evidence paths per criterion. Rejected: `completion_criteria` is durable plan
state read by `_criteria` at every step evaluation, so widening it touches
storage, validation and evaluation to express something the schema already
supports — criteria are a list, so two facts are two criteria. The live model
confirms that reading is natural once stated.

**The prevention fix is the load-bearing one.** Better rejection detail only
buys a second attempt; the guidance change means the first plan is correct, and
the heartbeat gets one plan revision by budget override.

## Verification

See `build_history/phase4/verification/EVIDENCE_PATH_PLAN_REPAIR.md`.
