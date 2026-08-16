# Tool-layer repair: live verification

Date: 2026-08-16

Verifies `TOOL_LAYER_EFFICACY_REPAIR_2026-08-16.md` against the running
deployment, plus the follow-up chat-loop work.

## Deploy

Pre-deploy `deploy/check-nous.sh`: status ok, worker alive, crashes 0, WAL 0
bytes, 2 dead jobs (pre-existing, not actionable).

The running image was tagged `nous-harness:pre-2026-08-16-toolfixes` before
rebuilding, so a rollback is `docker compose up -d` against that tag rather
than a revert-and-rebuild. `docker compose up -d --build nous`, then
`check-nous.sh` again: status ok, worker alive, crashes 0, WAL 0 bytes.

No version bump. Per `VERSIONING.md` this is PATCH — fixes and refactors, no
new tool and no durable-contract change; the SQLite schema, the three
transaction contracts, and the HTTP API are untouched.

## Verified in production

`invalid_input:file_not_found` reaching the model, from the live `events`
table:

```
21:05:36 tool_started  task_id=None {"tool_id":"read_file"}
21:05:36 tool_failed   task_id=None {"reason":"invalid_input:file_not_found","tool_id":"read_file"}
```

and the reply it produced: *"I tried to read `nonexistent-file.md`, but the
file doesn't exist in the workspace — the read returned a `file_not_found`
error. If you're looking for a specific file, I can search the workspace…"*

Against `trace_b6c93b04` (2026-08-10), where the same request produced three
`execution_error`s, spent every round, and taught the model nothing. One call
now, and the model names both the fault and the next action.

`task_id` is `None` on these rows because a chat turn has no task; the column
populates on the agent path, which is where the attribution was missing.

## Method for the rest

Everything else was probed against the deployed model on a **copy** of the
production database, never production itself: core memory and retrieval are
present (a bare probe is easier than production and approves wording that fails
live), and nothing written during a probe reaches real state. The model
boundary was wrapped to record every control decision verbatim, which is the
only way to tell a repeat from a refinement. Probe instances, database copies,
and workspace fixtures were removed afterwards.

## What the probes settled

**`oneOf` control schema works against llama.cpp's grammar.** No
`SCHEMA-FAIL`, and every `call_tool` decision since carries its `tool_id`.
Precedent was `agent/schema.py:65`, which already ships a `oneOf` in a live
structured schema.

**The repeat guard holds.** Three byte-identical decisions produce one
`tool_started`:

```
### decision = {"action":"call_tool","tool_id":"read_file","arguments":{"path":"notes/standup.md","start_line":1,"max_lines":5}}   ×3
  events: tool_started read_file ×1
```

**`call_tools` works and is chosen unprompted.** "what time is it, and
separately what is 17.5% of 3200?" produced

```
{"action":"call_tools","calls":[
  {"tool_id":"get_current_time","arguments":{"zone":"local"}},
  {"tool_id":"calculate","arguments":{"expression":"3200 * 0.175"}}]}
```

both ran, in declared order, in one round, 8.6 s, correct on both halves.

**Windowed read and name search behave.** A five-line window returned exactly
five lines and the model volunteered "the file has 40 lines total" —
`total_lines` reaching it. A name-only `search_files` located
`deploy-config.toml` without any knowledge of its contents.

**`get_current_time` removal was a regression** — measured, reverted, and
recorded in Fault C.

## What the probes refuted

Two attempted cures for the repetition, both failed, both reverted:

1. Recording the turn's own call before the observation.
2. Moving the observation after the current request, plus a harness-authored
   closing line to keep untrusted content out of the final position.

The second was measured with the result freshest **and** an explicit "never
repeat a call whose result is already above" in the window. Three
byte-identical `read_file` decisions regardless. So "the prompt did not move"
is falsified as the mechanism: it moved substantially and the decision did not.

The surviving clue is size — a short observation (a clock reading) is followed
by `respond`, a long one (file contents, a path list) by a repeat. The next
attempt should begin by measuring that, not by proposing a third mechanism.

## Left open

- The repetition's actual cause. Contained by the guard; the guard saves the
  tool call, never the generation call.
- `tests/store/test_task_properties.py::test_no_operation_sequence_reaches_an_impossible_state`
  fails: hypothesis found a sequence reaching `expired` while
  `pending_action_id` is still set, which the property allows only for
  `cancelled`. **Pre-existing** — confirmed by stashing this work and
  reproducing on a clean tree. A real latent state-machine question, untouched
  here.
- `pytest tests/security tests/contract` as an explicit pair fails 35 tests,
  also pre-existing and also confirmed by stashing. The full default suite
  passes, so no real configuration hits it.
