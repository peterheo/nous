# Live verification — stale fetches, dead evidence paths, emptied revisions

Date: 2026-07-27. Verified against the running `nous` container on peter-sys
after `docker compose up -d --build nous`. Decision entry: DECISIONS.md,
"A fetch tool must not answer from cache, and a dead evidence path must name a
live one (2026-07-27)".

## What was wrong

`task_e3d5d58e` ("Hi Nous, what's the weather for Friday?") completed with:

> The weather forecast for Falls Church, VA on Friday, July 31, 2026, is not
> available in the current search results. The most recent data shows a high of
> 87°F and a low of 64°F for today (Tuesday, July 27) …

2026-07-27 is a Monday. 2026-05-05 is a Tuesday, and the AccuWeather page the
task fetched read `Tue, May 5 … Hi: 87° … Lo: 64°`, with a 10-day forecast
spanning 5/5–5/14. The task read a three-month-old page and relabelled it as
current.

Event trail (`task_e3d5d58e`):

| Time | Event |
| --- | --- |
| 13:06:14 | `web_search` ok — generic snippets, nothing for July 31 |
| 13:06:23 | `mcp.firecrawl.scrape` → `action_denied: tool_not_allowed` (step 2's tool called while step 1 was active) — revision 1 |
| 13:06:59 | `mcp.exa.get_contents` → `ok: true`, content dated May 5 |
| 13:07:25, 13:07:36 | `decision_refused: completion_criteria_failed` ×2 → `loop_detected` — revision 2 |
| 13:07:46 | plan v3 keeps only the completed search step |
| 13:08:05 | `completed` |

## Fixes and their evidence

**1. Exa served a cached crawl.** `servers/exa_bridge.py` posted
`{"ids": [url], "text": true}`; `/contents` returns the stored crawl unless a
freshness control is given. Not incidental — `task_380154df` fetched three
different weather sites through the same tool earlier that day, got three stale
pages, and concluded "the weather sites returned stale or incomplete data"
after 8 tool calls.

Now sends `maxAgeHours: 0`. `livecrawl` is the deprecated spelling and is not
used. Verified by `task_9311fe03`, which fetched the same AccuWeather URL:

```
Today's Weather | Mon, Jul 27 More humid with sunshine mixing with some clouds
Hi: 87° Tonight: An evening thunderstorm; otherwise, mostly cloudy Lo: 70°
10-Day Weather Forecast | Today7/27 87° 70° … Tue7/28 80° 69° …
```

Same URL, same tool, correct day. Before the change it returned `Tue, May 5`.

**2. Unresolvable evidence path reported as an ordinary miss.** The criterion
was `latest.output.mcp_result.text`; the exa bridge wraps its row as
`{"results": [...]}` (`_render_contents`), so content sits at
`latest.output.mcp_result.results.0.text`. The refusal said only
`observational evidence`.

`evaluate_observational` now returns `UNRESOLVED_EVIDENCE` when the path is
absent, distinct from a path resolving to null/false, and
`_unresolved_evidence_detail` enumerates the receipt's real paths. Observed
live on `task_fab3ee26`, where the planner wrote
`latest.output.body.status_code`:

```
the evidence path "latest.output.body.status_code" does not resolve in this
step's receipt … Paths that do resolve here: latest.ok, latest.output,
latest.output.body, latest.output.body.results, latest.output.body.results.0,
latest.output.body.results.0.snippet, … latest.output.status_code,
latest.tool_id
```

**3. A revision could finish by deleting the work.** Plan v3 was the completed
search step alone; lineage resolved it onto the old receipt, so the plan read
as done. `validate_plan` now raises `P5_REVISION_PROGRESS` when every step of a
revision is already complete.

## The fourth fault, found by deploying the first three

`task_fab3ee26` ran the three fixes above and failed on `max_plan_revisions`
after one tool call, committing plans v2, v3, and v4 byte-identical. Two causes,
both introduced by fix 2:

- `equivalent_step_ids` keyed lineage on description, tools **and** completion
  criteria (62e2553). Rewriting a criterion is the only repair for a dead
  evidence path, so the repair orphaned the receipt that proved the step done.
  Lineage is now keyed on description and tools alone.
- The refusal detail ended `Return revise_plan with the criterion kept and its
  evidence rewritten to one of those`. Details are events, so they persist in
  `recent_observations` and are re-read every iteration; the model re-executed
  the imperative each turn. Refusal details must read as findings.

Regression coverage for both:
`tests/maintenance/test_unresolvable_evidence_repair.py::test_rewriting_only_the_criterion_keeps_the_observation`
and `::test_the_refusal_does_not_read_as_a_standing_order`.

## Result

`task_620f14f1`, same question that produced the useless answer:

> Tomorrow (Tuesday, July 28) in Falls Church, VA is forecast to be overcast
> with a high of 78°F and a low of 70°F. There's also a chance of sunshine with
> a few clouds and possible afternoon thunderstorms in spots …

4 decisions, 1 tool call, 38.7s, 0 revisions. Correct weekday.

Health after deploy: status ok, worker alive, crashes 0, queue 0/0/0, WAL 0.
Offline suite 812 passed, 2 deselected; `ruff check` and `ruff format --check`
clean.

## Follow-up: resolved planning feedback and search-step fallback

`task_9f3fba1f` repaired an initial `P2_EVIDENCE_REQUIRED` rejection, but the
resolved `plan_rejected` event stayed in `recent_observations` and prompted
three byte-identical revisions before the first tool call. Once the search
completed, the model also called `mcp.firecrawl.scrape` from a step whose tool
list contained only `web_search`, producing the same `tool_not_allowed` shape
seen at 13:06:23. With no revision budget left, the task failed.

`recent_observations` now excludes plan rejections at or before the latest
successful plan publication, preserving the audit row while ending its model-
context lifetime. `augment_fetch_steps` now gives registered content-fetch
fallbacks to steps naming `web_search` as well as `web_fetch`, so a semantic
insufficiency check has a legal fetch move inside the active step. Regression
coverage is in `tests/maintenance/test_resolved_plan_rejection.py` and
`tests/m9/test_policy_denial_revision.py`.
