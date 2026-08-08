# Live verification — same-tool repetition bound (2026-08-08)

Deployed `614ac45` to the running harness on peter-sys. The change withdraws a
tool from a step once that step has dispatched it more than
`max_step_tool_dispatches` (6) times, counting dispatch *decisions*.

Pre- and post-deploy: worker alive, queue `queued=0 running=0 dead=3`, WAL 0.
The three dead jobs predate this work and are unchanged by it.

## The risk this had to clear

The mechanism's only real hazard is firing on legitimate fan-out — a step that
calls one tool several times against genuinely different targets. Two live
tasks were run against it.

**`task_41480f7d`** — *"Find the dinner menus for Le Diplomate and Rooster &
Owl in DC and name one main dish from each"* — completed in 57.9s, 7 decisions,
6 tool calls, with a correct answer naming a main from each restaurant.

```
step_65ea2  {'mcp.exa.search': 1}          <- 2 actions, ONE dispatch decision
step_9ef64  {'mcp.exa.get_contents': 2, 'mcp.firecrawl.scrape': 1}
step_tool_repetition events: none
```

This is the design's central property observed live: `exa.search` ran **two
actions from one decision** because they were dispatched as a parallel batch,
and the counter recorded 1. Had the limit counted actions, as the first draft
did, a wider fan-out would have consumed it twice as fast for the same amount
of model deciding.

`get_contents` reached 3 actions across 2 decisions on one step — exactly the
multi-target fetch the limit must never break — and was untouched.

**`task_c38510db`** — the search-and-fetch baseline — completed in 35.7s, 5
decisions, 2 tool calls, one dispatch per (step, tool), no event. In line with
the same goal's earlier runs at 32.7s and 36.9s, so the added per-iteration
`step_tool_dispatches` read costs nothing measurable.

## What is not verified

The mechanism has not been observed *firing* against real traffic, only
declining to fire when it should not. Its trigger is rare by construction —
six dispatch decisions of one tool on one step, which happened three times in a
fortnight — so a live positive needs either a pathological task to recur or a
deliberately constructed one. The refusal path itself is covered offline, in
`tests/integration/test_agent_flow.py`, which drives a step to its limit and
asserts both the withheld dispatch and the `loop_detected` payload naming the
tool.

Also unverified against real traffic: that six is the right threshold. It is
fitted to ten samples, sits in `AgentSettings`, and is snapshotted per task with
a fallback for tasks created before it existed. Revisit once more tasks have
accumulated — the check is `step_tool_dispatches` per (task, step, tool) against
whether the task completed.
