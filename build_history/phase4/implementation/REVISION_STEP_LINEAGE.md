# Implementation: a plan revision must not orphan work already done

Triggered by `task_bf69565a` (2026-07-27, "Hi Nous, what's the weather for
tomorrow?"), which `failed` on `max_plan_revisions` after making exactly one
tool call. Not a regression from the receipt-envelope repair: every plan version
wrote the correct `latest.output.body.results`, and the same
`repeated completion refusal` death appears in `task_c4cfe838` (2026-07-20) and
`task_d6bb38d3` (2026-07-21), a week before that repair. Fixing the envelope
paths let tasks live long enough to reach this older trap.

## What actually happened

The one `web_search` succeeded with 8 results under plan v1's seq1
(`step_ee59f75d`). The model then chose `revise_plan` to add a fetch step —
reasonable, and plausibly the sufficiency guidance working. `commit_plan` writes
a fresh `new_id("step")` for every step in the revision, including the seq1 it
left byte-identical, so the replacement seq1 (`step_14108198`) had no actions.

`latest` resolves per step, so its criteria returned `observation not found`,
and the step could never complete however often the tool had already succeeded:

```
step_ee59f75d (v1)  latest.output.body.results  -> True
step_14108198 (v2)  latest.output.body.results  -> False
```

Two identical refusals then triggered `loop_detected` →
`revise_plan` → new step ids → an identical refusal. Three rounds exhausted the
revision budget. `consecutive_failures` stayed 0 throughout: completion refusals
are recorded with `record_event`, not `record_strike`, so nothing else bounded
the loop.

Underneath sits a scope asymmetry. `tasks.recent_observations`, which builds the
model's context, is task-wide (`WHERE task_id = ?`, no step filter);
`validators._observation` resolves `latest` per step. The model could see the
successful search in its own context and was correct that the criteria held; the
validator, looking only at the new step, was correct that they did not. Neither
side was wrong and nothing told either about the other.

## Changes

**Lineage, resolved at read time.** `tasks.equivalent_step_ids` returns the step
ids across a task whose description, tools, and completion criteria are all
byte-identical — the canonical JSON already stored — ordered by plan version.
`validators._observation` scopes `latest` to that set rather than to one step id.

Read-time and not a migration on purpose: `step_id` is a primary key and
`actions.step_id` references it, so the identity cannot be reused across plans
and the rows must not be repointed. Every plan version stays exactly as
committed, and the audit trail keeps showing which step each action was actually
dispatched for.

Identity is the whole step text, so a revision that edits a step in any way
gets a genuinely fresh step with no inherited history, and lineage widens `latest`
across plan versions only — never across sibling steps. Verified against the real
task: seq1 links four identical versions and resolves; the seq2 fetch steps link
their own three and stay unobserved.

**A refusal that says what to do.** `evaluate_observational` now distinguishes
"`latest` resolved to nothing" from "the action id you named does not exist" —
only the first is repairable by calling a tool. `execution._missing_observation_detail`
renders it as an instruction naming the step's tools, and says explicitly that a
result visible in context from another step does not count for this one, which is
the belief the model was acting on. A step with no tools is told to revise
instead, since no tool call can ever satisfy it.

**A remedy that does not feed the loop.** On `repeated_completion_refusal`,
`refuse_completion` now checks whether the step has any observation. If it does
not, revising is precisely wrong — a revision mints fresh step ids, so the
replacement is unobserved for the same reason and the next refusal is identical.
It records a `completion_without_tool_call` strike and lets the model retry with
the instruction above, bounding it by `max_consecutive_failures` instead of
spending a plan revision. When the step *does* have an observation and the
evidence path is simply wrong, the existing revision behavior is unchanged —
that is the 2026-07-25 case and it stays covered.

The strike is deliberately recorded under its own event type rather than as a
second `decision_refused`: that row would become the `previous` payload the loop
check compares against, and the next repeat would stop being detected at all.

**The seam made visible.** `recent_observations` now carries `step_id` on every
action, so the model can see which step produced each receipt instead of
inferring the boundary from a refusal.

## Note on an existing test

`tests/m9/test_agent_loop.py::test_repeated_completion_refusal_revises_plan`
passed `{"timezone": "local"}` to `get_current_time`, whose argument is `zone`.
The call was denied, so the step never had an observation and the test was
exercising the unobserved path rather than the revision it is named for. The
arguments are corrected, and it now covers the case it claims.
