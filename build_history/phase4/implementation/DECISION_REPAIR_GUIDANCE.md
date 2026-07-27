# Implementation: decision rejections tell the model what to do instead

Every task death in the 2026-07-24..27 series was a *recovery* failure rather
than a detection failure. The validator or schema caught the fault correctly
each time; the task died because the message sent back to the model did not say
what to do differently. This closes that at its largest remaining site, the
decision path.

## What was wrong

`graph.decide` gets two attempts per iteration. On rejection it built the repair
prompt from `invalid_reason`, which for every `SchemaValueError` was the raw
identifier:

```
Your previous decision was rejected: all_steps_complete_requires_finish_or_revise.
Return one corrected object matching the same decision schema.
```

An identifier is not an instruction. A model told that has no way to learn which
decisions are still legal, so it resends the same shape, the second attempt fails
too, and the iteration spends a consecutive-failure strike. Three iterations kill
the task. `task_380154df` hit this once alongside the envelope defects.

It also mattered more after the `fail`-message repair landed. `fail` now
validates instead of raising, so a model giving up once every step is complete no
longer dies at `fail_message` — it reaches
`all_steps_complete_requires_finish_or_revise` instead, where `fail` is not a
legal decision. The strike had moved rather than gone.

## Changes

`harness/agent/schema.py` — `_DECISION_REPAIR` maps every rejection identifier
the decision path can produce to an instruction naming the legal alternative, and
`decision_repair_guidance` renders one, falling back to the generic
schema-mismatch text for anything unmapped. The entry for the rejection above now
reads:

> every step in the plan is already complete, so the only decisions available now
> are finish and revise_plan. If the work answers the goal, return finish with
> that answer in `result` — an honest partial answer that states what you could
> not determine is still a finish. If the plan cannot answer the goal at all,
> return revise_plan

The partial-answer clause is the part that matters for the moved strike: it tells
a model that wants to give up how to do so legally, which is exactly what
`task_380154df` needed and never learned.

`harness/agent/graph.py` — `invalid_reason` now holds a stable identifier on
every branch, including the two that previously held prose
(`output_truncated`, `invalid_json`) and the initial value
(`decision_schema_mismatch`). The retry prompt renders it through
`decision_repair_guidance`. The `invalid_decision_output` event keeps `reason` as
that identifier — so the payload is now uniformly greppable, where before it was
a mix of prose and identifiers — and gains a `guidance` field holding the text
the model actually received.

No decision semantics changed. The same decisions are legal in the same states;
only the rejection text differs.

## Deliberately not changed

Whether `fail` should be legal once every step is complete. It is not, and that
is defensible — a completed plan that cannot answer the goal has `revise_plan`,
and an honest partial answer is a `finish`. Making `fail` legal there is a
behavior change with no evidence behind it; making the constraint legible costs
nothing and is what the failure actually called for.

The plan path (`plan.py:330`, `P0_*` rule ids) is untouched. It has its own
rejection vocabulary, replans rather than retries, and did not present here.
