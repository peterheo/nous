# Implementation: a criterion waiting on an uncalled tool is not unsatisfiable

Eighth entry in the 2026-07-24.. recovery-failure series, and the same shape as
the rest: the validator detected the fault correctly, and the task died because
the message back to the model named the wrong repair. Committed `7e27eb9`.

## What was wrong

`task_91235450` (2026-07-28 18:59, *"if the weather is nice tomorrow at 8pm, can
you schedule time for pickleball with my wife for an hour in my calendar?"*).

Plan v1 step 2 declared three tools — `next_occurrence`, `add_duration`,
`mcp.gcal.create_event` — with one criterion each. The model ran the two time
tools, read step 1's search results (thunderstorms tomorrow evening), correctly
declined to create the event, and called `complete_step`.

The create-event criterion `latest.output.mcp_result.id` did not resolve, and
`_unresolved_evidence_detail` answered:

> the evidence path "latest.output.mcp_result.id" does not resolve in this
> step's receipt, so this criterion **can never hold however often the tool
> succeeds**. Paths that do resolve in it: latest.ok, latest.output.amount,
> latest.output.iso8601, latest.output.timestamp, latest.output.unit,
> latest.output.weekday, latest.tool_id. A revision that rewrites this
> criterion's evidence to one of those…

Both halves are false. The criterion was waiting on `mcp.gcal.create_event`,
which the step had simply not called — calling it was a legal next move. And
the paths offered came from the `add_duration` receipt, i.e. the wrong half of
the step.

The function assumed a step declares one tool, so the latest receipt is the only
receipt the step will ever have. **Any** multi-tool step reaches that branch the
moment its first tool returns.

The model obeyed. Plan v2 kept the criterion; v3 and v4 rewrote it onto
`latest.ok`, hollowing out the check the step existed to make, and dropped the
time tools. Revisions hit the cap of 3 and it gave up with a bare `fail`,
recorded as *"the model reported failure without a stated reason"*.

Note the death signature: this burned the **revision** budget.
`consecutive_failures` stayed 0 and no strike was ever recorded, which is why it
does not look like the prior seven.

## Changes

`harness/agent/execution.py` — `_unresolved_evidence_detail` first asks which of
the step's declared tools have produced no receipt. If any have not, it names
them and reports the criterion as *not yet decidable rather than
unsatisfiable*, and deliberately offers **no** paths: the paths available come
from the tools that have run and describe the wrong half of the step. The "can
never hold" wording appears only once every declared tool has run.

`harness/agent/validators.py` — new `observed_tool_ids`, and
`step_resolvable_paths`. The second closes a latent inconsistency found while
fixing the first: `evaluate_observational` resolves `latest.<path>` newest-first
across **every** receipt in the step's lineage, explicitly so a step may mix
tools with different envelopes, while the offer was built from the newest
receipt alone. It could withhold legal paths, including the one the criterion
was reaching for.

## Tests

`tests/integration/test_agent_flow.py`, two functions, both verified red against
the pre-fix code and green after:

- `test_a_criterion_waiting_on_an_uncalled_tool_is_repaired_by_calling_it` — a
  two-tool step, `complete_step` after the first tool only. Asserts the refusal
  names the uncalled tool and does not say "can never hold", and — the invariant
  that matters — that calling the tool finished the step with `revisions == 0`.
- `test_a_dead_evidence_path_is_answered_with_every_receipt_the_step_earned` —
  both tools run, path resolves nowhere. Asserts the wording *is* "can never
  hold" and that the earlier tool's fields survive in the offer.

Scoped run per DECISIONS.md 2026-07-21: `tests/integration tests/crash
tests/observability tests/store tests/unit` — 302 passed. `ruff check` and
`ruff format --check` clean on the three touched files. Full suite deferred to
the pre-deployment ceremony.

## Not fixed here

1. **The planner guidance is wrong for this whole tool class.** `plan.py`
   `_OBSERVATION_GUIDANCE` states *"There are exactly three envelope shapes"*
   and directs any `mcp.` tool to `latest.output.mcp_result.<field>`. There is a
   fourth: `execution.py` rewraps the receipt for `verifiable` + external +
   `confirmation_policy: "always"` tools as
   `{"result": <original output>, "reconciliation": <verify evidence>}`, so the
   real path is `latest.output.result.mcp_result.<field>` — and `mcp_result`
   there is a JSON *string*, so no `.<field>` suffix resolves at all. The model
   wrote the path the guidance told it to. Since every external mutation
   currently holds `confirmation_policy: "always"`, and `_SIDE_EFFECT_GUIDANCE`
   *requires* an observational criterion on the final side-effect step, the
   planner is compelled to write an observational criterion for exactly the tool
   class whose envelope the guidance misdescribes. This fix makes that fail at
   the honest moment with real paths offered; it does not stop it failing.
   Peter directed a durable-contract repair — see
   `docs/plans/RECEIPT_RECONCILIATION_ENVELOPE.md`.

2. **Conditional steps have no vocabulary for "moot."** A step whose criterion
   asserts an effect contingent on a runtime finding is unsatisfiable when the
   condition is false. Here the weather was bad, the model was right not to
   create the event, and there was no way to say so. Unresolved, and the reason
   this task had no good ending even with the message repaired.
