# A fallback step is a step that can never complete (2026-08-17)

## Symptom, as the operator met it

"Nous is requiring confirmation to do web searches when it didn't before." What
that named, on inspection, was not a confirmation at all: chat answered

> I started a task for that: task_1bbdc6b1. It's still running — ask me again
> in a moment and I'll tell you what it found.

where two days earlier the same question had come back with the forecast in the
same turn. That sentence is `chat.py`'s fallback when the task it originated has
not settled within `[chat].inline_task_wait_s = 45.0`.

## What was not wrong

`web_search` is not confirmation-gated and never was. It registers at the
default `confirmation_policy = "not_required"` (`harness/tools/external.py:72`),
and all 76 dispatches in the live database — the last at 17:08 on the day of the
report — carry `requires_confirmation = 0`. Every MCP search backend
(`exa.search`, `exa.get_contents`, `firecrawl.search`, `firecrawl.scrape`,
`cloudflare.search`) still holds `confirmation_policy = 'not_required'` in
`mcp_tool_policies`, and every `mcp_tool_snapshots` hash still matches the
live catalog, so the drift rule at `mcp/manager.py:241` — which voids a policy
and falls back to `"always"` — had not fired. Last `mcp_drift_detected` was
2026-08-16 02:37. The only confirmation-gated tools live are the intended ones:
`mcp.gmail.*` and `mcp.gcal.create_event`.

## The fault

`task_1bbdc6b1` ("Hi Nous, what's the weather for today?", 17:44) planned:

1. *Fetch today's forecast for Falls Church, VA* — `mcp.firecrawl.scrape`,
   `mcp.exa.get_contents`. Ran at 17:44:25, succeeded at 17:44:28 with the NWS
   forecast: high 89°F, low 73°F, isolated thunderstorms, 20% precipitation.
2. *If the primary fetch fails or returns insufficient data, fall back to a web
   search…* — `web_search`, `mcp.exa.get_contents`, `mcp.firecrawl.scrape`.

Step 2 is written to be skipped. Completing a step requires a receipt from that
step, so with step 1 already successful there is no legal move: `complete_step`
was refused at 17:44:47 (`completion_criteria_failed`, "no tool has run for this
step yet"). The refusal named the legal alternative correctly, and the model
took it — v2 replaced step 2's tools with `[]` and one asserted criterion, which
is exactly the repair the conditional-side-effect rule prescribes. It then
revised *again* (v3, dropping the completed step), and the two revisions after
that were byte-identical to the plan in force, so `P5_REVISION_CHANGES_NOTHING`
rejected both, the revision budget went, and the task parked at
`waiting_for_user` 124 seconds in — holding the answer the whole time.

Three weather tasks died this way in one afternoon (`task_1bbdc6b1`,
`task_937a7f03`, `task_82d8e6a9`), and none of them reached the user.

The invitation was ours. `_INFORMATION_SUFFICIENCY_GUIDANCE` told the planner to
put follow-up tools "in the lookup step **or in a fallback step**" — the second
half recorded in DECISIONS.md 2026-07-27 and true only of a fallback that always
runs. llama.cpp read it that way and planned search → fetch, both steps running,
which is why this never surfaced before the vLLM swap on 2026-08-17. vLLM reads
it as licence for a contingency stage, and a contingency stage is unfinishable.

## The repair

Remove the invitation and say why one step suffices. `harness/agent/plan.py`:
the sufficiency rule now puts every follow-up search or content-fetch tool on
the lookup step itself, naming the mechanism that makes it work — the tools
array is an allow-set, so execution may satisfy one step through any tool in it
and move between backends without a second step, which is precisely what
`augment_fetch_steps` already arranges. Beside it, a no-contingency-step rule:
every step planned is a step that will run, never one conditional on an earlier
step failing.

Not touched: the conditional-*side-effect* rule, which is about a goal-level
condition ("if the weather is nice, add the event") and whose no-tool asserted
reporting step remains the correct repair when a branch proves empty.

## Verification

Red first: `test_the_planner_is_never_invited_to_write_a_step_that_runs_only_on_failure`
in `tests/integration/test_agent_flow.py` fails on the old wording. Offline
suite 827 passed, 11 deselected; `ruff check` and `ruff format --check` clean.

Deployed to peter-sys (`docker compose up -d --build nous`), health `ok`, worker
alive, zero crashes. Three live chat turns through `POST /chat`:

| Task | Goal | Plan | Outcome |
| --- | --- | --- | --- |
| `task_a215cb83` | weather for today | search (4 tools) → fetch (3 tools) | completed, 46.6 s, AccuWeather forecast, 0 revisions |
| `task_46975f4f` | weather for today | same shape | completed, 49.0 s, same answer, 0 revisions |
| `task_9ea90d23` | weather today | rejected twice at planning | failed, 16.5 s, `P3_SIDE_EFFECT_GATE_PLACEMENT` |

No contingency step was planned in any of them, no `guidance_requested` was
written, and no task parked at `waiting_for_user`. The fault this file is about
is gone.

## What this did not fix

**1. The inline wait no longer covers the task.** Both successful runs took
46.6 s and 49.0 s against `inline_task_wait_s = 45.0`, so chat still answers "I
started a task… ask me again". Under llama.cpp the same goals measured 30.4–42.7
s on 2026-08-15 and settled inside the window.

This is not engine speed, which was checked rather than assumed. vLLM decodes
**+35%** faster than llama.cpp on this box (82.9 against 61.3 tok/s, trial
2026-08-17), and the stored plans reproduce that independently: over weather
goals only, implied output rate is 26.8 tok/s against 20.2, +33%. What moved is
output length — 256 plan tokens against 162 at the same two steps, 1.6× — so a
faster call still takes longer, and a lookup costs four of them (plan, two
decisions, finish). The levers are output length and step count, or the wait
itself; all are operator decisions and none belongs in this repair. (vLLM n=5
here, and prefill remains unmeasured on vLLM at roughly parity per the trial —
directional, not tight.)

**2. `P3_SIDE_EFFECT_GATE_PLACEMENT` kills one weather ask in three.**
`side_effect_indexes` counts any step holding a tool whose `side_effect_level`
is not `"none"`, and every external *read* — `web_search`, the MCP fetches —
is `"external"`. So an asserted criterion on a read-only lookup step is
rejected as a misplaced mutation gate, and the planner is never told that a
search step counts as one. Pre-existing (five such rejections on 2026-07-29)
but sharply up since the swap: 7 rejections and 3 task deaths on 2026-08-17
against 1 on 08-15 and 2 on 08-14. Diagnosed, not repaired — it is a separate
fault with its own remove/repair/augment decision.
