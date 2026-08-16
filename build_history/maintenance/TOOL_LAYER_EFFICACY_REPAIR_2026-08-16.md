# Tool-layer efficacy repair

Date: 2026-08-16

## Outcome

Five faults found by sweeping the production `events` record rather than the
source tree — 650 `tool_started` rows spanning 2026-07-18 to 2026-08-16. All
five were invisible offline: each had a green test proving the mechanism it
had, not the outcome it produced.

The record that started it:

```
tool_started 650   tool_completed 592   tool_failed 58   tool_denied 12

  28  secret_detected     exa.get_contents 12, firecrawl.scrape 10, web_search 5, firecrawl.search 1
  23  mcp_tool_error      gcal.create_event 9, exa 8, firecrawl 4, gcal.list 2
  11  tool_not_allowed    start_task 6, get_weather 4, task 1
   5  execution_error     read_file 3, list_directory 1, create_reminder 1
   2  timeout             firecrawl.scrape, web_search
```

## Fault A — one CDN asset URL cost the whole page, and sometimes the task

`secrets.redact` names two entropy families apart (`high_entropy` for the
credential backstop, `high_entropy_url_path` for a hashed segment in a public
URL), and `observation._scrub` has weighed them differently since 2026-07-29,
when counting asset paths against the density cutoff discarded whole articles.

`secrets.check` cannot express that split — `secrets.py:348` returns
`SecretMatch("high_entropy")` for a URL-path hit — and
`drop_redacted_results` was the one caller making a **drop** decision from
`check`. The 2026-07-29 repair taught `redact` and `_scrub`; the drop path
was never taught.

Where that becomes total: a provider returning a single result. Reproduced
exactly against the real detector —

```
redact patterns -> ('high_entropy_url_path',)     # not a credential
check           -> SecretMatch('high_entropy')     # a credential
drop_redacted_results -> dropped=1, results=[]
gateway._execute_external -> {"redacted": True}   # whole call fails
```

Production consequence, `trace_ef0adc97` (2026-08-15 03:35): one asset URL
dropped the sole `mcp.exa.get_contents` result, the call failed
`secret_detected`, and the step's criterion cited
`latest.output.mcp_result.results.0.text` — dead with it. Three *successful*
`firecrawl.scrape` calls in the same task could not rescue it:
`decision_refused` (P2_EVIDENCE_PATH) → `plan_revised` → `plan_rejected` ×2 →
`P5_REVISION_CHANGES_NOTHING` → `guidance_requested`, parked at
`waiting_for_user`.

`firecrawl.scrape` survives far heavier detector traffic (single events at
`count=108`, `count=112`) because its body is not a `results[]` list and so
takes the `_scrub` path the fix covered.

**Decision: repair.** `drop_redacted_results` now scrubs each item with the
same `_scrub` the whole body gets, and keeps an item whose every hit is the
URL-path family — redacted in place, never whole. Any credential-family hit,
or anything `_scrub` fails outright, still drops the item entire, so the
gateway's empty-list hard fail stays reachable.

This is deliberately **stricter than the whole-body policy**, which would
merely redact a credential in place: a `results[]` body can afford to lose one
item and keep the rest usable. Using `_scrub` verbatim was implemented first
and rejected — its test went green with the AWS-key item *kept*, which would
have widened the policy on a security boundary well past the fault.

`drop_redacted_results` now returns `ResultsFilter` rather than a 3-tuple, so
the gateway can audit both halves. Items kept through an in-place redaction
reach `normalize` already clean, so its own scrub finds nothing and the
redaction would otherwise go unrecorded.

## Fault B — every named builtin error was flattened to `execution_error`

`gateway._failure_reason` mapped everything outside Timeout / Egress /
Credential / MCP to the literal `execution_error`. So `file_too_large`,
`invalid_timestamp`, `timezone_required`, `duration_out_of_range`,
`invalid_time`, `invalid_timezone`, `invalid_weekday`,
`unsupported_expression`, `exponent_too_large`, `result_out_of_range` — every
string a builtin raises to say what to fix — never reached the model. A missing
file raised a bare `FileNotFoundError` from `path.stat()` and arrived the same
way.

`trace_b6c93b04` (2026-08-10 01:03): `read_file` three times,
`execution_error` three times, all three of `max_tool_rounds` spent, turn
committed. `read_file` is 0 for 3 all time. This is the CLAUDE.md trap about a
refusal that does not name the legal alternative.

**Decision: repair.** New `ToolInputError` carrying a reason from
`registry.TOOL_INPUT_REASONS`, surfaced as `invalid_input:<reason>`. The
vocabulary is closed at the gateway boundary, not by convention: a reason
outside the set falls through to `execution_error`, because the flattening was
also what kept exception text — paths, provider bodies — out of a
model-visible receipt. `read_file` and `list_directory` now distinguish
missing from wrong-type, and `calculate` names a `SyntaxError` rather than
surfacing a message that quotes the input.

## Fault C — the most-called tool returned what the prompt already said

`get_current_time`: 124 calls, most-used builtin, p50 0.00 s. Both flows
already inject `grounding_block` (local date, weekday, timezone, offset) and
`current_instant_block` (sub-second local `iso8601` with its offset) — the
whole of what `get_current_time(zone="local")` returns. Its only unique field,
`utc_iso8601`, `grounding_block` withholds deliberately (`temporal.py:65-70`).

The tool costs nothing. The **round** costs a generation call, and
`max_tool_rounds = 3`.

**Decision: remove from `CHAT_TOOLS` — then reverted the same day.** The
removal was measured against the deployed model and the measurement was wrong;
the corrected one is below, and the reversal is the durable result.

Re-measured on one production database snapshot, three runs each, minutes
apart, counting everything the turn spends rather than only its tool calls:

| "what time is it?" | offered | removed |
| --- | --- | --- |
| tool calls | 1 | 0 |
| tasks originated | 0 | **1** |
| latency | 4.0–5.5 s | **13.7–16.7 s** |

Given no clock it can call, the model answers a time question by originating a
durable task. `AUTO_TASK_CLAUSE` names "anything live, external, or real-time"
as task-worthy, and without a clock tool the current time reads as exactly
that. The tool that looked like pure waste is what keeps the cheapest question
in the system cheap.

The original measurement reported "2 rounds → 0 rounds". It counted
`tool_started` only, so the removed case scored a task origination as zero
cost, and its 2-round baseline did not reproduce — the offered case is 1 round.
A control run with the flat schema restored confirmed the `oneOf` change was
not involved: the flat schema originates the task too, so `CHAT_TOOLS`
membership was the only variable.

`add_duration` and `next_occurrence` keep naming the CURRENT INSTANT block as a
timestamp source alongside the tool. That was independently correct and
survives the revert — both sources are real, in both flows.

## Fault D — tool events could not be attributed to a task

`gateway._event` omitted `task_id` for `tool_started`, `tool_completed`,
`tool_failed`, and `tool_denied`, though `execute()` receives it and passes it
to `tool_tokens_redacted`. The column exists. Every finding in this document
had to be reconstructed by joining on `trace_id`.

**Decision: repair.** `task_id` threaded through the four sites.

## Fault E — no partial read, and nothing found a file by name

`read_file` had no way to read part of a file, and its own `_MAX_READ_BYTES`
(1 MB) was five times the `output_limit_bytes` it is registered with (200 kB),
so a file in between was read whole and then flattened by `cap_output` into a
`{"preview": …}` prefix — truncated, unparseable, no way to ask for the rest.
`search_files` required a content pattern, so "where is the config file" was
unanswerable without already knowing a string inside it. Its description was
50 bytes against `next_occurrence`'s 358: the time tools were rewritten after
live failures, the file tools never were, and the file tools are the ones
failing.

**Decision: augment.** `read_file` takes `start_line` and `max_lines` and
returns `total_lines` plus, while more remains, `next_start_line` — a
truncation the caller can act on rather than a flag it must interpret. Its
byte budget sits under the spec's cap so a window never degrades into a
preview. `search_files` makes `pattern` optional and returns `output.paths`
when omitted. Ranges are enforced in the handler because `registry.validate`
implements types, not `minimum`.

Not done, deliberately: regular expressions and case-insensitive search. Both
are beyond the fault and the first carries a ReDoS surface on model-supplied
input.

## Verification

Offline: 720 passed, 10 deselected. `ruff check` and `ruff format --check`
clean. Every fix was red first.

Live: probed against the deployed model and a **copy** of the production
database, so core memory and retrieval were present — a bare probe is easier
than production and approves wording that fails live. Production was never
touched; the probe instance, its database copy, and its workspace were removed
afterwards.

- `tests/live/test_chat_probes.py`: 3 passed, 1 skipped.
- Time questions: correct in every run, with the round counts tabled above.
- Name search: the model located `deploy-config.toml` by name alone.
- Windowed read: returned exactly the 5 lines asked for and volunteered "the
  file has 40 lines total" — `total_lines` reaching the model.
- Named error: `invalid_input:file_not_found` reached the model, which said
  the file does not exist and offered to search by name — against the
  2026-08-10 trace where three `execution_error`s taught it nothing.

## Fault F — the turn re-ran calls it had already made (diagnosed and contained)

Captured at the model boundary, the repeats were byte-identical — same
`tool_id`, same arguments, three times — so never exploration. Structured
decisions decode greedily (`llm/client.py:101`), so round N+1 re-derives round
N unless the prompt moved, and almost nothing moved: only the observation is
appended, `append_tool_observation` puts it before the current request, and it
is framed as untrusted. The model reread its own unanswered question last, with
output above it that it had no record of asking for. `agent/execution.py:155`
names this failure exactly, and the agent loop carries a guard
(`agent/graph.py:369`) and an instruction (`agent/execution.py:72`); chat had
neither.

**Decision: repair (schema), repair (guard), augment (parallel batch), and two
attempted cures that failed and were reverted.**

`CONTROL_SCHEMA` is a `oneOf` over the three actions, so `call_tool` requires
`tool_id`. Flat `required: ["action"]` had permitted
`{"action":"call_tool","arguments":{"glob":"*deploy*"}}` with no tool — captured
live — which the loop could only break on, ending the turn early with nothing
recorded. The grammar is prevention; `generate_response` keeps its own check,
per `agent/schema.py:65`. Verified live.

A repeated `(tool_id, arguments)` is no longer dispatched and gets an
observation naming what it already has and what it may do instead. Verified
live: three identical decisions now produce **one** `tool_started`.

`call_tools` carries a list of `{tool_id, arguments}`: admission is
all-or-nothing before anything runs, only `parallel_safe` tools are eligible,
in-batch duplicates are refused, and observations return in declared order.
Verified live — "what time is it, and separately what is 17.5% of 3200?" became
one decision running `get_current_time` and `calculate` together.
`TOOLS_OFFERED_CLAUSE` was rewritten with it, because it read "exactly one tool
per decision" and a capability clause is wrong the moment the turn can do more.

A denial now names what *is* available, as a second observation rather than a
richer receipt: a failed receipt's `output` is somewhere completion criteria
resolve evidence paths, and a denial is not evidence.

**Two cures were attempted and both failed live.** First, recording the turn's
own call before the observation. Second, moving the observation *after* the
current request so the result rather than the unanswered question is freshest,
with a harness-authored closing line to keep untrusted content out of the final
position. Measured with the observation last and an explicit "never repeat a
call whose result is already above" in the window, the model still emitted
three byte-identical `read_file` decisions. Both reverted: neither earned its
keep, and the second moved untrusted content later for no measured return.

The repetition is contained by the guard, not cured, and the mechanism is **not
established** — "the prompt did not move" is falsified, because it moved a great
deal and the decision did not. The unexplained clue: a short observation (a
clock reading) is followed by `respond`; a long one (file contents, a path
list) is followed by a repeat.

## Left open

- **The turn still spends control rounds on repeated decisions**, per Fault F.
  The guard saves the tool call, not the generation call.
- **A denial does not name what is allowed.** 11 of 12 all-time denials are
  `tool_not_allowed` for an unregistered tool — `get_weather` (never
  registered), `start_task` and `task` (reaching for a `CONTROL_SCHEMA` action
  through the tool channel). All are dated 2026-08-10 with none since, and
  `AUTO_TASK_CLAUSE` has been reworked twice, so this may already be closed.
  Naming the allowed set in the denial would put content in a failed receipt's
  `output`, which evidence paths can resolve — its own decision.
- **Chat cannot request two tools at once** though all builtins declare
  `parallel_safe=True` and the graph honors it. CLAUDE.md records that the fix
  for "the model cannot say both" was the sequencing rule, not a wider schema.
- **`tests/security` and `tests/contract` run as an explicit pair fail 35
  tests.** Pre-existing on `main`, confirmed by stashing this work. The full
  default suite passes, so no real configuration hits it.
