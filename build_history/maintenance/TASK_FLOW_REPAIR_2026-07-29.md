# Task flow repair after `task_5c3dc0b5` (2026-07-29)

Evaluation requested by Peter: "393 seconds with 20 decisions and 9 tool calls
only to fail the task", plus a directed change — approving one search should
cover its retry.

## What the run actually did

`task_5c3dc0b5`, goal "if the weather is nice tomorrow at 8pm, can you schedule
time for pickleball with my wife for an hour in my calendar?" — the rerun of
`task_9271cd17` after that incident's clock repair. Terminal state `failed`,
`budget exhausted: max_steps`, spent `{steps: 20, tool_calls: 9, failures: 5,
revisions: 3}`, 393 s wall clock.

**It succeeded and reported failure.** `mcp.gcal.create_event`
(`action_0f6a75af`) returned `ok=true` at 13:32:29 and `artifact_memory_created`
wrote `mem_2f71bc18`. The event is real and correct: "Pickleball with Sarah",
2026-07-30 20:00–21:00 −04:00, description recording "Mostly sunny, high 85°, 0%
chance of precipitation". The morning's clock fix held — the date is right.

## Step ledger

Eleven of twenty steps produced no tool call:

| Steps | Cause |
|---:|---|
| 2 | premature `finish`, then `asserted_criteria_require_complete_step` |
| 3 | `completion_criteria_failed` ×2 on `latest.output.mcp_result.id`, then `loop_detected` |
| 1 | `plan_rejected` — `P3_SIDE_EFFECT_VERIFIABILITY` |
| 3 | revision v4, then `step_not_active` ×2 |
| 1 | `invalid_decision_output` — `call_tool_fields` |
| 1 | `step_not_active` on the final decision |

Plus two redundant tool calls (`mcp.exa.search`, `mcp.exa.get_contents` at
13:34:29 and 13:34:49) re-fetching a forecast already in hand.

**Confirmations were not the bottleneck.** Seven round-trips, ~36 s of 393 s
(9%), and confirmations consume no steps. Auto-approving every one of them
would have saved 36 seconds and zero steps; the task still dies on `max_steps`.

## Root cause

`servers/gcal_bridge.py` rendered all five event tools with `structured=False`.
The gateway (`harness/tools/gateway.py:452`) uses `structured_content` when
present and falls back to `result.content` otherwise, so `mcp_result` arrived as
a serialized JSON string:

```
"mcp_result": "{\"event\":{\"description\":\"Pickleball session with Sarah...\"}}"
```

Three things then collide:

1. `harness/agent/plan.py:63` teaches `latest.output.mcp_result.<field>`.
2. `harness/agent/validators.py:101` (`_field`) walks dicts and lists only; a
   string ends the walk, so **no** subfield path can ever resolve.
3. `P3_SIDE_EFFECT_VERIFIABILITY` requires an observational criterion on
   exactly the steps that write to a calendar.

Every calendar write was an unsatisfiable step. The model's
`latest.output.mcp_result.id` was correct against the documented contract.
`harness/memory/artifacts.py:64` carries a `_decode_json` helper that absorbed
the same string silently, which is why the artifact memory landed while the
criterion could not — two readers of one envelope, one decoding and one not.

Verified against the live receipt shape before and after:

```
output.mcp_result.event.event_id   -> (True, 'f914b1c6dde2cc86e76715f31d2490d5')
(before)                           -> (False, None)
```

## Changes

| Area | Change |
|---|---|
| `servers/gcal_bridge.py` | `_render` always returns text **and** structure; `structured` switch removed; 1.0.0 → 1.1.0 |
| `harness/store/tasks.py` | `partial_result` gains `performed_effects` |
| `harness/store/tasks.py` | `commit_plan` carries completed work across a revision instead of rewinding to seq 1 |
| `harness/store/tasks.py` | `_inheritable_confirmation` + `confirmation_reused` event |
| `harness/cli/agent_ui.py` | prints landed effects above the stop reason |

Governance for all four is in `docs/project/DECISIONS.md` (two entries dated
2026-07-29). The confirmation change is a recorded Phase 4 §6.5 deviation;
Phase 9 standing grants were declined as out of scope and remain gated.

## Redaction posture (checked, not assumed)

`drop_redacted_results` keys on a `results` list. A single-event payload has
none, so it returns untouched and whole-observation failure still applies —
the semantics the 2026-07-19 entry specified for single-document tools. Only
the search bridges do per-result dropping, and that is unchanged.

## Tests

Nine new functions, red before the change:

- `tests/contract/test_provider_bridges.py` — one parametrized test over
  create/get/update/delete asserting structure is present and mirrors the text.
  `FakeCalendar` grew GET/PATCH handling and non-token POST routing so calendar
  writes are exercisable at all.
- `tests/store/test_tasks.py` — confirmation inherited by an identical failed
  retry; **not** inherited after success or on different arguments
  (parametrized); revision keeps finished work; revision that edits the
  finished step starts it clean; landed effects reported; unlanded effects not.

`476 passed, 6 deselected` (was 465), `ruff check` and `ruff format --check`
clean.

## Deployment

Built and deployed on peter-sys the same day. `deploy/check-nous.sh`: status
`ok`, worker alive, crashes 0, queue empty, WAL 0 bytes. All four MCP servers
enabled; no new `mcp_drift_detected` (latest remains 2026-07-21), as expected
since only output rendering changed and snapshots cover name, description, and
schema.

## Not verified live

No live task was run against the model and no external call was made. The
end-to-end proof — a calendar task whose mutation step now satisfies its
observational criterion — needs an interactive confirmation from the operator
and is owed before this is considered closed.

---

# Addendum: `task_767bf643` — plan rejections with no repair (2026-07-29)

Peter reran the pickleball goal minutes after the envelope repair deployed and
hit `plan rejected: P2_VALIDATOR_REGISTERED`.

## Not a regression

`task_767bf643` never committed a plan (`plan_id` null, `revisions: 0`,
`steps: 0`), so none of the four earlier changes were on its path. The
envelope, `partial_result`, revision-pointer, and confirmation-inheritance
changes touch commit, dispatch, and reporting — not plan validation. The rule
predates them; plan generation is nondeterministic and landed on it this time.

The new `performed_effects` field did its job: `[]`, correctly reporting that
nothing was performed.

## Trace

```
14:10:49  task_created
14:11:12  plan_rejected  P3_SIDE_EFFECT_VERIFIABILITY  (with repair text)
14:11:31  plan_rejected  {'rule_id': 'P2_VALIDATOR_REGISTERED'}   ← no detail
          failed: "plan rejected: P2_VALIDATOR_REGISTERED"
```

`produce` allows one repair retry (`for attempt in range(2)`), feeding
`rejection_rule` and `rejection_detail` into the next instruction. The first
rejection pushed the planner toward deterministic-or-observational
verification; it chose `deterministic` with an invented validator; the second
rejection told it only the rule id. Out of attempts, zero steps spent.

## Two causes

**The set was closed and never shown.** `PLAN_SCHEMA` types `validator` as a
bare `{"type": "string"}` — correctly, since validators take call syntax like
`file_contains(path, text)` and an enum could not express that — and no prompt
named the four registered names.

**The rejection carried no detail.** `raise PlanRejected("P2_VALIDATOR_REGISTERED")`
with no dict, three lines above the comment documenting this exact failure for
`P2_EVIDENCE_REQUIRED` (task_af4d4db8, 2026-07-25). The sibling was missed.

## Changes

| Area | Change |
|---|---|
| `harness/agent/validators.py` | `SIGNATURES` maps each name to its call shape; `REGISTERED` derives from it |
| `harness/agent/plan.py` | `_VALIDATOR_GUIDANCE` names the closed set in the planner prompt |
| `harness/agent/plan.py` | `P2_VALIDATOR_REGISTERED` quotes the rejected name, lists the set, names the repair |
| `harness/agent/plan.py` | `P4_STEP_BUDGET` and `P4_TOKEN_BUDGET` gain counts and repair text |

`P1_CRITERIA_REQUIRED` and `P1_VERIFICATION_CLASS` remain bare deliberately:
`minItems: 1` and the `verification` enum make them unreachable through
structured output.

## Tests

Three functions, red first:

- an unregistered validator is rejected with the set it could have used
- the planner prompt names the registered validators
- one parametrized invariant over `P4_STEP_BUDGET`, `P4_TOKEN_BUDGET`, and
  `P2_VALIDATOR_REGISTERED`: every provokable rejection carries a `repair`

`481 passed, 6 deselected` (was 476). Ruff clean.

## Deployment

Rebuilt and deployed on peter-sys; `deploy/check-nous.sh` green.

## Still not verified live

Unchanged from above: no live task has been run against the model. Both this
repair and the envelope repair need one confirmed calendar task to close.

---

# Addendum 2: `task_0a92419c` — a search step with no way to fetch (2026-07-29)

Third rerun of the pickleball goal, third distinct failure. Terminal state
`failed`, reason "the model reported failure without a stated reason", spent
`{steps: 4, tool_calls: 1, failures: 1, revisions: 0}`.

## Trace

```
14:20:50  plan_rejected   P3_SIDE_EFFECT_VERIFIABILITY (repaired — the retry worked)
14:21:02  plan_committed  plan_64707ee5
14:21:09  mcp.exa.search dispatched → confirmed 14:21:12 → completed 14:21:14
14:21:29  step_completed  (seq 1)
14:21:36  action_denied   {"reason": "tool_not_allowed", "tool_id": "mcp.exa.get_contents"}
14:21:44  failed
```

Committed plan:

| seq | tools | criterion |
|---:|---|---|
| 1 | `mcp.exa.search` | `latest.output.mcp_result.results` |
| 2 | `mcp.gcal.create_event` | `latest.output.mcp_result.id` |

## Cause

`augment_fetch_steps` triggers on a step whose tools intersect
`{web_search, web_fetch}` or `_FETCH_FALLBACK_TOOLS`
(`mcp.firecrawl.scrape`, `mcp.exa.get_contents`). Step 1's only tool was
`mcp.exa.search` — in none of those sets. No fallback was added, so when the
model correctly decided snippets could not settle the 8pm condition, the tool
it needed was not on the step and the denial was structural.

This is the identical shape the 2026-07-24 entry fixed for `task_b71038ff`.
That repair enumerated `web_search`; the ratified MCP search tools
(`mcp.exa.search`, `mcp.firecrawl.search`, both live since 2026-07-19) were
never added to the trigger.

## Changes

| Area | Change |
|---|---|
| `harness/agent/plan.py` | `_SEARCH_TOOLS` names all three search tools; drives the trigger and the two-stage guard |
| `harness/agent/graph.py` | `tool_not_allowed` carries `allowed_tools`, single and parallel paths |
| `harness/agent/execution.py` | `deny_decision_or_revise` accepts and records `details` |

No tool surface widens: augmentation only offers tools already in the plan's
allowed set, and the fallback list is unchanged.

## Tests

Four functions, red first — `web_search` passed and both MCP search tools
failed, isolating the gap exactly:

- one parametrized over `web_search`, `mcp.exa.search`, `mcp.firecrawl.search`:
  every search step is given a way to fetch what it finds
- a deliberate search-then-fetch two-stage plan is left uncollapsed
- `tool_not_allowed` names the step's own tools

`486 passed, 6 deselected` (was 481). Ruff clean.

## Also observed, not fixed here

Step 2's criterion was `latest.output.mcp_result.id`. The envelope repair makes
`mcp_result` walkable, but the real path is `mcp_result.event.event_id` — the
planner guessed the subpath. This is recoverable at execution time: the
criterion refusal lists the receipt's resolvable paths and the model can revise
against them, which is the machinery that already exists. Worth watching on the
next run rather than pre-emptively special-casing the calendar envelope in the
prompt.

## Still not verified live

Unchanged. No repair in this file has yet been proven against the live model.

---

# Addendum 3: `task_8d60dc18` — completed, and wrong (2026-07-29)

The first run to finish. `completed`, 8 steps, 4 tool calls: the three earlier
repairs held end to end. The answer was wrong in two independent ways.

## Committed plan

| seq | tools | criteria |
|---:|---|---|
| 1 | `web_search`, `mcp.firecrawl.scrape`, `mcp.exa.get_contents` | observational `latest.ok`; asserted "forecast is retrieved" |
| 2 | `mcp.gcal.create_event` | observational `latest.ok`; **asserted "Weather is determined to be nice and event is scheduled"** |

Step 1 shows addendum 2's `_SEARCH_TOOLS` repair working: all three fetch tools
were offered.

## Defect 1 — the gate came after the thing it gated

Step 2's asserted criterion carried the condition, and was marked
`"claimed": true` while the finish text told the operator "the conditions won't
be nice." Asserted criteria are evaluated at `complete_step`, which runs after
the step's tool — so on a side-effect step the condition is checked once the
event already exists.

Fixes: `P3_SIDE_EFFECT_GATE_PLACEMENT` rejects asserted criteria on a
side-effect step and names the repair; `write_preconditions` refuses a mutation
when an earlier completed step left an asserted criterion unclaimed.

## Defect 2 — the page could never be read

```
14:30:22  mcp.firecrawl.scrape  accuweather.com/.../weather-forecast/336255
14:30:26  failed  {"error": "secret_detected", "secret_pattern": "high_entropy"}
14:30:34  web_search  (fell back to snippets)
```

Same `arguments_hash b2656639…` failed identically in `task_5c3dc0b5`.
Reproduced offline: 12 markdown-wrapped asset URLs → 12 redactions > cutoff 10
→ whole observation discarded.

Root cause is token boundaries, not density. `_TOKEN` matches `\S{20,}`, so
`![i](https://cdn…/sprite.png)` arrives as one token; `strip("'\"[]{}(),")`
cannot remove a leading `![i](`, so `_queryless_public_url` returned False and
the wrapper was scored as one opaque high-entropy blob. A *bare* equivalent URL
produces zero redactions.

`_embedded_url` now locates the scheme inside the token. This **sharpens**
detection: path-segment and query checks apply to wrapped URLs where before
only the entropy score did, asserted by a new test that a credential inside
`[click](https://…/reset/<token>/confirm)` is caught. `high_entropy_url_path`
separates URL-path hits so they are redacted but not counted toward the
"mostly secrets" cutoff. The re-scan backstop is unchanged and the density
cutoff still fires on a genuine dump.

## Defect 3 — snippets carry no date

What the model reasoned from:

| Snippet | Problem |
|---|---|
| "Strong storms … **Thursday evening**" (patch.com) | undated cache; "Thursday" is crawl-relative |
| "**Tonight**: A heavy thunderstorm" (AccuWeather) | relative to unknown crawl time |
| "Sunny, high near **49** … **flurries** … low around **32**" (NWS) | a winter snapshot, returned for a July query |

A snippet-dating rule now states that relative words inside a snippet resolve
against an unknown crawl time, that a snippet can never settle a date-specific
question, and that a failed fetch leaves the condition unresolved. Guidance,
not enforcement — recorded as the weakest of the four repairs. Defect 2's fix
is what actually restores the dated page.

## Calendar

Listing 2026-07-30 showed **one** pickleball event, not three: the two earlier
artifact memories are records of events already removed, and memory rows
survive calendar deletion by design (Phase 8 allows no automatic memory
deletion). `8ed301b368a2cce52eeeedd90b2ad825` deleted at the operator's
direction via `mcp.gcal.delete_event`; the follow-up list returned no
pickleball event.

## Tests

Seven new functions: gate placement rejected; unclaimed condition blocks the
side effect; claimed condition passes; markdown page of asset URLs survives;
credential in a wrapped URL path still caught; density still discards a real
dump. `492 passed, 6 deselected` (was 486). Ruff clean.

## Live status

The three earlier repairs are now proven against the live model — this run
committed a plan, dispatched confirmed tools, wrote the calendar, and reported.
The four repairs in this addendum are not yet live-proven.
