# Plan revision orphaned the receipts it promised to keep (task_075b3f2d)

**Date:** 2026-08-01
**Trigger:** operator report — "plan revision budget exhausted but the cal
events were created."
**Task:** `task_075b3f2d`, goal "I'm going to be in Spain and France from
August 31 to September 17…", origin api, failed at 20:04:50Z.
**Status:** repaired offline, full suite green, not yet deployed.

## What the operator saw

The task failed with:

```json
{"reason": "plan revision budget exhausted",
 "completed_steps": [],
 "performed_effects": [5 × mcp.gcal.create_event]}
```

`completed_steps: []` beside five performed effects. The calendar is correct —
Barcelona, San Sebastian, Nice, Provence, Paris, each dispatched, each
operator-confirmed, each `ok: true`, no duplicates. `tool_calls` stopped at 5
and nothing was written after the failure began. The defect is that the task
reported having done nothing, and burned its revision budget doing so.

## The chain

**1. Trigger — a flattened evidence path.** Plan v1's step declared
`mcp.gcal.create_event` and five observational criteria, all with evidence
`latest.output.mcp_result.event_id`. The receipt nests one level deeper:
`latest.output.mcp_result.event.event_id`. `_OBSERVATION_GUIDANCE` teaches
`latest.output.mcp_result.<field>` for mcp tools, and gcal's `<field>` is
`event`, so the planner flattened it. This is the known receipt-envelope class
and is *not* what killed the task — the harness detected it correctly and named
the repair.

**2. The harness made a promise.** `_unresolved_evidence_detail`
(`execution.py:270`) refused completion, listed every resolvable path, and said:

> A revision that rewrites this criterion's evidence to one of those keeps the
> observations already recorded for this step, because lineage follows the
> step's description and tools.

**3. The revision voided it.** `tasks.equivalent_step_ids` keys lineage on
`(description, tools)`. Plan v2 fixed the evidence path exactly as instructed —
and also wrote its explanation of the fix into the `description` field and set
`tools: []`. Confirmed against the live database:

```
v1 step_0e0610ab  lineage ['step_0e0610ab']  has_observation True   (5 receipts)
v2 step_d7a0bcab  lineage ['step_d7a0bcab']  has_observation False
v3 step_d24dbb4c  lineage ['step_d24dbb4c']  has_observation False
v4 step_f41f47d5  lineage ['step_f41f47d5']  has_observation False  (0 receipts)
```

v4's evidence path is letter-perfect and resolves against nothing.

**4. Three gaps closed the loop.**

- `validate_plan` had no rule rejecting an `observational` criterion on a
  `tools: []` step. P3 checks only the converse. So a step that
  `_missing_observation_detail` calls unsatisfiable at *evaluation* time
  committed three times, each time past the last point where a repair prompt
  still exists.
- `build_plan_instruction(revision=True)` said only "Preserve verified
  progress." It never stated the lineage rule, so the model edited the one
  field it had to leave alone.
- `load_observations` (`graph.py:348`) scoped observations to the *current
  plan's literal step ids*. A revision mints fresh ids for every step, so
  **any** revision emptied `observed` — including a correct criterion-only
  repair. `has_observation` in `prepare_decision` used the same literal test
  and disagreed with the lineage-aware `validators.has_step_observation` used
  by `refuse_completion` twenty lines away. Consequence: after every revision
  `active_step_ready` was false, criteria were not evaluated, and the model was
  told nothing had been observed.

That last one is why the trace shows no `complete_step` attempt on v2, v3, or
v4 — just three consecutive revisions into `budget_exhausted`. The harness told
the model its work had vanished, and the model believed it.

## Event trace

```
20:00:55  plan_committed              (v1, dead evidence path)
20:01:15  action_dispatched … ×5      each confirmation_requested → granted → action_completed
20:02:53  action_completed            (5th, all ok:true)
20:03:03  decision_refused            finish → blocked_by completion_criteria_failed
20:03:17  decision_refused            complete_step → completion_criteria_failed
20:03:28  decision_refused            identical payload
20:03:28  loop_detected               repeated_completion_refusal → route "revise"
20:03:45  plan_revised v2             description rewritten, tools emptied
20:04:11  plan_revised v3             (no complete_step attempted in between)
20:04:36  plan_revised v4
20:04:49  budget_exhausted            max_plan_revisions
```

## Repair

Remove / repair / augment: one augment, two repairs. Operator chose all three.

1. **Augment** — `P2_EVIDENCE_NEEDS_A_TOOL` in `validate_plan`: an
   observational criterion on a step with an empty tools array is rejected at
   commit, with a repair naming both legal alternatives (make the criterion
   asserted, or declare the tool that produces the receipt).
2. **Repair** — the revision instruction now states the lineage rule: a step
   keeps its observations only if description and tools are copied verbatim,
   and a criterion repair copies the step unchanged.
3. **Repair** — `load_observations` scopes across `equivalent_step_ids`, and
   `prepare_decision` uses `validators.has_step_observation`, so all three
   call sites now resolve lineage the same way `evaluate_criteria` always did.

Nothing was removed; each mechanism has a reason to exist.

## Tests (red before green)

In `tests/integration/test_agent_flow.py`:

- `test_a_step_that_permits_no_tool_may_not_be_checked_against_a_receipt`
- `test_a_revision_is_told_what_preserves_the_receipts_it_already_earned`
- `test_a_criterion_only_revision_leaves_the_step_ready_to_complete` — drives
  the whole sequence: dead path → refusal → criterion-only revision →
  completion, asserting the tool is not re-called and the post-revision
  decision prompt says the criteria are satisfied. Before the repair it failed
  on that last assertion, which is the defect stated exactly.

Offline suite: 533 passed, 6 deselected. `ruff check` and `ruff format --check`
clean.

## Not addressed here

The flattened `mcp_result.event.event_id` path itself. `_OBSERVATION_GUIDANCE`
teaches one level under `mcp_result`, and nested payloads will keep provoking
this. The refusal machinery now handles it correctly, so it costs one revision
rather than a task — but a planner that saw the actual receipt shape would cost
zero. Left for the step-efficiency work.
