# Conditional side-effect plan repair

- **Verified:** 2026-07-28
- **Triggers:** live tasks `task_23c654f6` and `task_57c70cda`
- **Failure:** two planning attempts per task rejected by
  `P3_SIDE_EFFECT_VERIFIABILITY`
- **External effect:** none; both tasks failed before plan commit or tool
  dispatch

## Root cause

Both tasks asked Nous to check tomorrow's weather and create a calendar event
only if the weather was nice. The deterministic P3 gate correctly requires
every step through the final side-effect step to carry a deterministic or
observational criterion.

A model-only replay against a disposable copy of `/data/harness.db`, using the
exact `task_57c70cda` task/session ID and admitted memories, reproduced both
live planning attempts:

1. The first plan put the weather lookup in an observational step, then added a
   standalone no-tool step whose only criterion was the asserted judgment that
   the weather had been assessed, followed by the calendar mutation.
2. The repair plan kept the standalone step. It added an evidence field to the
   asserted criterion but left `verification: "asserted"`. Evidence is ignored
   for that class, and a no-tool step cannot produce a `latest.*` receipt in any
   case.

The rejection detail named only the global rule and a `latest.ok` example. It
did not identify the offending step, distinguish an asserted criterion with an
evidence field from an observational one, or explain that a no-tool judgment
must be merged into an evidence-bearing step. The model therefore repeated the
same invalid structure on its one repair attempt.

## Repair

The P3 gate and its safety boundary are unchanged.

Planning guidance now tells conditional plans not to put a model judgment in a
standalone no-tool asserted-only step before a mutation. The judgment belongs
in the same step as the observational lookup it evaluates. If the condition is
false at execution, the remaining mutation is replaced during plan revision by
one new no-tool reporting step; a revision containing only already-completed
steps remains forbidden.

A P3 rejection now reports every offending step through the final side effect
with:

- its one-based step number;
- its declared tools;
- its criterion verification classes.

The repair detail distinguishes the two legal repairs:

- a no-tool asserted-only step is merged into the preceding evidence-bearing
  lookup step or restructured around a real registered tool;
- a tool-bearing step gains an observational criterion tied to an actual
  receipt path.

It also states explicitly that adding an evidence field while leaving
`verification: "asserted"` does not change the verification class, and that
the mutation's own verifiable criterion must remain intact.

## Verification

The regression
`test_an_asserted_only_conditional_step_gets_an_actionable_plan_repair`
replays the exact structural failure with `read_file` and `write_file`. It was
red before the change because the rejection carried no `offending_steps`, then
green after the repair; the corrected second plan commits while the immutable
first rejection remains in the audit log.

Offline ceremony:

- `458 passed, 6 deselected`;
- `ruff check .` clean;
- all 189 Python files formatted.

Pre-deployment durability checks:

- newest second-disk backup
  `harness-20260728T033014Z.db`: `integrity_check: ok`;
- current-tree initialization against a consistent live-database copy:
  `integrity_check: ok`, zero foreign-key violations, and identical
  task/event/migration counts before and after (`110 / 5397 / 16`).

The rebuilt `nous` container carries the same `plan.py` SHA-256 as the tested
tree. Its authenticated health report is `ok`, the worker is alive with zero
crashes, and there are zero queued, running, or dead jobs.

Finally, the model-only replay was repeated through the actual deployed code
against a fresh disposable database copy. Attempt 1 reproduced the standalone
asserted step. Attempt 2 merged the asserted weather judgment into the
observational search step, retained observational time and calendar criteria,
and committed plan `plan_c24efae9`. Planning alone was invoked: no weather or
calendar tool was dispatched and no provider state changed.
