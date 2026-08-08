# Design — bounding same-tool repetition within a step

Not normative. A design for operator review; `docs/plans/` amends nothing.

## The fault

A step may call the same tool without limit. Nothing stops it until a
task-wide budget runs out, by which point the task has usually failed.

Measured over 206 (task, step, tool) triples since 2026-07-25:

| calls to one tool in one step | triples |
|---:|---:|
| 1 | 181 |
| 2 | 15 |
| 3 | 6 |
| 5 | 1 |
| 6 | 1 |
| 8 | 1 |
| 10 | 1 |

The three worst:

```
10x web_search          "remote Engineering Manager ..." rephrased    task failed
 8x web_search          "top story on Hacker News" rephrased          100.2s task
 6x mcp.exa.get_contents 6 paths guessed on ONE domain                task failed
```

`task_bd7c6f2a`'s eight searches cost ~24s of model time plus the 9.3s plan
revision they eventually forced — a third of a 100.2s task.

## Why the existing mechanisms cannot catch it

§6.4 defines an action fingerprint as `(tool_id, arguments_hash)` and fires
`loop_detected` on the same fingerprint three times, or two consecutive
identical receipts. **Every pathological case above has distinct arguments**,
so distinct fingerprints and distinct receipts. Nine of the ten triples with
≥3 calls varied their arguments. The rule is blind to rephrasing by
construction, not by implementation shortfall.

`max_tool_calls` (30) and `max_steps` (20) are task-wide, so they bound the
damage only after it has consumed the task.

The invitation is explicit, and correct as far as it goes: when a step's
criteria are mechanically satisfied but judged semantically insufficient,
`build_decision_instruction` tells the model to *"call a tool allowed by this
active step with better arguments or return revise_plan"*. Nothing bounds how
many times it may take the first option.

## What was rejected

**Semantic classification of "same target".** The obvious idea — repeated calls
at one target are a loop, distinct targets are legitimate fan-out — does not
survive the data. Domain works for URL tools (three restaurants on three
domains is legitimate; six paths on one domain is not) but there is no
equivalent for the rest, and it misclassifies real work in both directions:

```
3x mcp.exa.search        three different restaurants     legitimate, looks repetitive
5x mcp.gcal.create_event five different trips            legitimate, looks repetitive
```

Any classifier good enough here needs to understand intent, which is the thing
this system deliberately does not put in a deterministic gate.

**Lowering the identical-observation threshold from 3 to 2.** Measured
separately: it fires correctly today, catches only the identical subset, would
have saved ~4s on the 100.2s task, and spends `max_plan_revisions` — itself 6
of 22 budget deaths.

**A new entry in the budget family.** `max_steps`, `max_tool_calls`,
`max_consecutive_failures`, `max_plan_revisions`, `deadline_at` all terminate
the task on exhaustion (§6.1). Terminating a task because one step was
persistent is the wrong remedy, and would turn a recoverable situation into
the failure mode this is meant to prevent.

## Proposed mechanism

Widen the **trigger** for the loop detection that §6.4 already defines, and
reuse its existing recovery unchanged.

> A step that dispatches the same `tool_id` **six times**, whatever the
> arguments, withdraws that tool for the rest of the step and emits
> `loop_detected` with reason `step_tool_repetition`. Only when no callable
> tool is left is the next decision required to be `complete_step` or
> `revise_plan`.

**Corrected on review, twice.** The first draft counted *actions*, which a
parallel batch inflates: six fetches in two batches would have tripped a limit
meant for six separate decisions. Counting decisions instead also re-reads the
data — the six-path case is 4 decisions, not excessive, while the two
`web_search` loops are 8 and 9 against a legitimate maximum of 5. And the first
draft blocked the whole step; withdrawing one tool is better, because a search
step that has searched six times still has the fetch fallback it should have
used.

Recovery is what §6.4 already specifies for a repeat: force `revise_plan` if
revision budget remains, else `fail`. Nothing new to design or test there.

Enforcement follows the pattern already in `graph.py:481-489`, where
`all_steps_complete` makes `complete_step` an illegal decision and a violation
raises `SchemaValueError` for the in-place retry. Here `call_tool` and
`call_tools` become illegal for that step. The instruction changes to match, so
the prompt and the enforcement carry the same rule — the convention the tool
allowlist already follows.

No new state: the count is `len([a for a in list_actions(task) if a.step_id ==
step.step_id and a.tool_id == tool_id])`, read where `prepare_decision` already
reads actions.

### Why six

Strictly above the highest legitimate count observed (5, the five-trip
`create_event` step) and at or below every pathological one (6, 8, 10). Five
would fire on that legitimate step; seven would miss the six-path case.

This is fitted to ten samples and should be treated as provisional — the
threshold belongs in `AgentSettings` so it can move without a code change, and
should be revisited once more tasks have accumulated.

### What it is worth

Honestly: little on average, a lot in the tail. It would have saved roughly six
dispatches across a fortnight — about 25s — and changed nothing for the 196
triples that call a tool once or twice. Its value is that two of the three
tasks it would have caught **failed**, after minutes of work. It is a guard on
the worst case, not a speed-up of the common one.

## The four questions

1. **What new thing can the system do?** Refuse a seventh call to one tool from
   one step, and require the model to complete or revise instead.
2. **What must never happen?** Legitimate fan-out must not be broken — a step
   fetching five different pages, or creating five events, must still work. The
   limit must be per (step, tool), never per step or per task, or a
   search-then-fetch step would count both against one budget. It must never
   terminate a task directly; the remedy is revision, and only the existing
   revision budget may fail the task. And it must not fire on a step that is
   making progress by design, which is why the threshold sits above every
   observed legitimate count rather than at a round number.
3. **Which tests prove it?** A step calling one tool five times with distinct
   arguments still completes (fan-out unbroken). A sixth call is refused with
   `loop_detected` naming `step_tool_repetition`, and the refusal names
   `complete_step` and `revise_plan` as the legal moves — a recovery message
   that does not name the legal alternative is the failure this codebase has
   already paid for twice. A step that alternates two tools is not caught by
   either tool's count. Exhausted revision budget fails the task through the
   existing path rather than a new one.
4. **How does it recover halfway through?** The count is derived from durable
   `actions` rows, so a crash mid-step re-derives it exactly. No counter to
   reconcile.

## Spec impact

An amendment to §6.4's loop-detection paragraph — widening the trigger, leaving
the recovery as written. Not the budget list, and no §9 stop line is touched.

## Open question for the operator

The threshold is fitted to ten samples. The alternative is to ship it as
observation-only first — emit `loop_detected` and let the run continue — gather
a fortnight of data on how often it would have fired and against what, then
enable enforcement. That costs one deploy and delays the guard, and it is the
`answer_distillation_shadow` pattern this codebase already uses for exactly
this kind of uncertainty.
