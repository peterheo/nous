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
