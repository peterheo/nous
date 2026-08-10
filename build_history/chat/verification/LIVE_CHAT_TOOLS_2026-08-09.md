# Live verification — chat tool loop and task origination (2026-08-09)

Deployed to the running harness on peter-sys and probed against the live
model and the real assembled context. Two prompt defects were found here that
the full offline suite (654 green) did not catch — both are recorded below,
because both are the kind of thing only a live probe finds.

## What was deployed

`docker compose up -d --build nous` from `/root/nous`, three times: the
original build, the clause-composition repair, and the one-call-per-decision
repair. Config live: `[chat].auto_task = true`, `auto_task_max_per_session =
3`, `max_tool_rounds = 3`.

Pre-existing `degraded` health throughout, from three dead jobs dated
2026-08-01 and 2026-08-06 (`job_b5c3ae6b`, the llama.cpp context-window death
already fixed by `--kv-unified`; and the 08-06 cold-start pair the retry
backoff addressed). Unrelated to this change, left alone — requeuing a task
from 08-01 under a since-changed model config is its own decision.

## Defect 1 — the prompt selected one capability when the turn had two

**Symptom, live:** "what is the weather in Barcelona right now?" answered
*"You'll need to check a weather service or app."* — verbatim the sentence
`NO_TOOLS_CLAUSE` exists to prevent, and no task was created.

**Mechanism:** clause selection was `if candidate_tools / elif auto_task /
else`. Making the router offer tools on every substantive turn meant the first
branch always won, so `AUTO_TASK_CLAUSE` *and* `NO_TOOLS_CLAUSE` both became
unreachable in production. The model was never told it could start a task.

**Repair:** compose rather than select. Local tools and task origination are
independent capabilities and a turn can have both; the prompt now carries a
clause per capability present, falling back to `NO_TOOLS_CLAUSE` only when
there are none. Pinned by
`test_every_capability_the_turn_has_is_named_in_the_prompt`, written red
first.

## Defect 2 — the model wrote tool calls as prose

**Symptom, live:** "what time is it in UTC" returned
```` ```action get_current_time({"zone": "UTC"}) ```` ` as *reply text*. The
audit record for the turn held one event, `turn_committed` — no
`tool_started`, no `invalid_control_output`. The control call succeeded and
the model chose `respond`, writing a simulation into the response.

The same symptom is recorded in `chat.py`'s own comment from an earlier
iteration. It returned in a new form: after the first repair, single-tool
turns worked, but *"what time is it in UTC, and separately what is 17.5% of
3200?"* produced two ```` ```tool_use ```` blocks in prose. The model wanted
two calls at once; `CONTROL_SCHEMA` permits one `tool_id` per decision and
gives it no way to express simultaneity, so it fell back to writing them out.

**Repair (wording, measured not drafted):** `TOOLS_OFFERED_CLAUSE` now names
the mechanism (`set action to call_tool`), names the failure mode explicitly
(a written-out call "is a promise you have not kept" and "runs nothing"), and
states the sequencing rule — *exactly one tool per decision, you are asked
again after each result*. Naming both the mechanism and the failure mode
together is what held, matching the earlier recorded finding about this same
clause.

The schema was deliberately **not** widened to a parallel batch. The agent
loop has a bounded parallel path; the chat turn does not need one, and adding
it would be a second batching surface for a saving of one round.

## Results after both repairs

| Probe | Result |
|---|---|
| `what time is it in UTC right now?` | *"It is Monday, August 10, 2026, at 00:31 UTC."* — real `get_current_time` call, no simulation |
| `what is the weather in Barcelona right now?` | *"I can't do that in this turn, so I started a task for it: task_df5e86eb."* plus `task: {task_id, goal}` on the response |
| `what time is it in UTC, and separately what is 17.5% of 3200?` | Both answered correctly (00:33:50 UTC; 560) |

Audit record for the two-tool turn: `tool_started`/`tool_completed` for
`get_current_time`, then `calculate`, then `get_current_time` again —
**three** executions. The model re-called a tool it had already run, spent the
full `max_tool_rounds = 3`, and answered from the fallback plain call. The
answer was correct and the budget behaved exactly as designed; the wasted
round is an efficiency observation, not a defect, and is the first datum for
tuning the default.

End to end: `task_df5e86eb` reached `completed`, with two external calls —
`web_search` (`nous-search.nous-provider.workers.dev`) and
`mcp.exa.get_contents` — each through the ordinary disclosed-action path.
Chat-originated work runs on exactly the same durable rails as operator-typed
work, which was the whole reason for declining the ephemeral path.

## What is still unverified

Streaming. A three-round turn is silent for its whole duration; the two-tool
probe took several seconds with no output until the end. SSE remains deferred
to v1.1 and is now the largest gap between this and the interaction it was
modeled on.
