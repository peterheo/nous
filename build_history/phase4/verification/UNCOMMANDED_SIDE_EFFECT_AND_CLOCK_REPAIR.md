# Uncommanded side effect and operator-local clock repair

- **Verified:** 2026-07-29
- **Trigger:** live task `task_9271cd17`
- **Goal:** "if the weather is nice tomorrow at 8pm, can you schedule time for
  pickleball with my wife for an hour in my calendar?"
- **External effect:** one real Google Calendar event created, and a memory row
  distilled from it. Both are the reason this is a defect record and not a
  planning note.

## What happened

The task reached `failed` with the reason "I cannot schedule the pickleball
event … the event should not be created." Ten seconds before that, it had
created the event.

| Time (UTC) | Event |
| --- | --- |
| 01:31:29 | task created; operator-local time 2026-07-28 21:31 EDT, Tuesday |
| 01:32:00 | `add_duration(timestamp=2026-07-29T01:31:50Z, +1 day)` → `2026-07-30`, Thursday |
| 01:32:00 | `web_search("… Falls Church Virginia tomorrow evening 8pm")` |
| 01:32:21 | `decision_refused` on step 2's criterion |
| 01:32:32 | `mcp.gcal.create_event` dispatched, `requires_confirmation=true` |
| 01:32:36 | `confirmation_granted`; receipt `ok: true` |
| 01:32:46 | task `failed`; `artifact_memory_created` `mem_434b74ce` |

## Four defects, one chain

**1. The clock block offered a UTC instant as ambient context.**
`grounding_block` rendered both `iso8601` (local, `2026-07-28T21:31-04:00`) and
`utc_iso8601` (`2026-07-29T01:31Z`). Between the operator's evening and UTC
midnight those name different calendar days. The model did relative arithmetic
from the UTC field and landed on Thursday 2026-07-30 — two days out, not one.
`add_duration` was correct; its input was not.

**2. The search query delegated "tomorrow" to the provider.** The query carried
the literal word, which a search provider resolves against its own clock. The
snippets returned describe *that* evening's weather ("Tonight: a heavy
thunderstorm"), neither the intended day nor 8pm.

**3. A memory fact ended the task instead of reaching the operator.**
`mem_9fd4d931` records the wife as busy Monday, Tuesday and Thursday evenings.
Because defect 1 produced Thursday, the fact matched and was cited as a second
reason to abandon. On the correct day — Wednesday — it does not apply. Downstream
of defect 1, but it is the failure the operator noticed first.

**4. The refusal left performing the side effect as the only legal move.**
Step 2's criterion was conditional: "If weather is nice, the calendar event is
created successfully." Having judged the weather bad, the model tried to close
the step and was told:

> no tool has run for this step yet … call `mcp.gcal.create_event` for this step
> before completing it

`_missing_observation_detail` named exactly one move. It complied. This is the
same class as the 2026-07-28 conditional-plan repair — a message that states
what was rejected without naming the legal alternative — but the first instance
to produce a real-world write. The plan repair deployed earlier that day is what
let this plan commit at all, so it moved the failure from the planning gate into
execution, where the identical defect was still present.

## Repair

`harness/temporal.py` — `grounding_block` renders the operator-local snapshot
only; `utc_iso8601` is withheld. `iso8601` keeps its offset, so the instant
stays unambiguous and convertible, and `get_current_time(zone="UTC")` still
answers in UTC for a caller that asks. The block now also states that
relative-date arithmetic starts from `iso8601`, and that a relative date word
must be resolved to an explicit date before it reaches a tool argument or a
search query.

`harness/agent/execution.py` — `_missing_observation_detail` takes the registry.
When any tool the step declares has `side_effect_level != "none"`, the refusal
names both moves: call the tool if the step should still happen, or return
`revise_plan` replacing it with a no-tool reporting step if the step was
conditional and its condition turned out false. The terse read-only message is
unchanged, preserving the `task_bf69565a` and `task_91235450` repairs. The test
is the broad `side_effect_level` check rather than a read/write split: every MCP
tool registers as `external` and no per-tool policy on this deployment marks one
read-only, so the registry has no basis to call any of them safe. The wording is
correct for a read, which has no false condition to abandon.

`harness/agent/graph.py` — the three `evaluate_criteria` call sites pass
`deps.gateway.registry`.

## Verification

- `tests/integration/test_agent_flow.py::test_a_false_precondition_never_leaves_the_side_effect_as_the_only_legal_move`
  — red before the change with the live message verbatim, green after. Asserts
  the refusal names `revise_plan` and that no write is dispatched.
- `tests/unit/test_temporal.py` — three cases: the block renders exactly one
  calendar day (red before, green after), it keeps the offset that makes its
  instant unambiguous, and an explicit UTC clock observation still reports UTC.
  This module had no test coverage before, which is how the trap shipped.
- Full offline suite: 462 passed, 6 live ceremonies deselected. `ruff check`
  and `ruff format --check` clean.
- The scenario was reproduced offline before the fix — a two-step plan whose
  second step declares only a mutating tool yields the exact live refusal text.

## Not repaired here

Defect 3 has no mechanism behind it. The `ask_user` decision already exists and
was available; nothing in the harness pushed the model toward it when a
retrieved fact contradicted the goal. Fixing the clock removes this instance —
the fact no longer matches — but not the class. Worth a separate decision on
whether a retrieved fact that blocks a goal should force `ask_user` before
`fail`.

## Operator remediation

`mem_434b74ce` tombstoned via `python -m harness.cli.memory delete`. The
calendar event itself was removed by the operator; the gcal bridge exposes
`list/get/create/update` and no delete tool, so the harness cannot retract its
own calendar writes.
