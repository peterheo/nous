# Repair: the finish decision was truncated by the control-plane token budget

## Symptom

`task_989c86a7` (2026-07-25 12:33, goal "What's my schedule for next week
looking like?") failed with `budget_exhausted: max_consecutive_failures` after
doing all of its work correctly. It resolved the date range, retrieved 37
calendar events across three `mcp.gcal.list_events` calls, and completed every
plan step. It then died producing the answer:

```
12:38:37 invalid_decision_output  {"reason": "structured output was not valid JSON..."}
12:39:02 invalid_decision_output  {"reason": "finish_result"}
12:39:38 invalid_decision_output  {"reason": "structured output was not valid JSON..."}
12:39:38 budget_exhausted         {"budget": "max_consecutive_failures"}
```

This is the third distinct defect presenting as "budget exhausted"; the budgets
are not too small, tasks die on three consecutive strikes.

## Cause

The `finish` decision is the only decision whose payload is prose for the user
rather than a small control object — the whole answer travels in its `result`
string. `loop.py` sized that call with `max_output_tokens_decision = 400`, a cap
whose docstring in `llm/client.py` describes it as "sized for one small decision
object".

A week with 37 events does not fit. A bare one-line-per-event listing is already
1495 characters (~374 tokens) before JSON escaping, the decision wrapper, or any
prose. Reproduced against the live generation server with the real event data
from the failing task:

| `max_tokens` | `finish_reason` | `completion_tokens` | parses? |
|---|---|---|---|
| 400 | `length` | 400 | no — `Unterminated string` |
| 1200 | `stop` | 856 | yes |

Two behaviors turned one truncation into a task death:

1. `client.py` never inspected `finish_reason`, so a generation cut off by the
   cap was reported as ordinary malformed JSON.
2. The repair prompt therefore told the model its output "was not valid JSON"
   and asked for a corrected object. The model, having obeyed the schema
   perfectly, regenerated the same oversized answer and hit the same wall.
   Three strikes, dead.

The tell in the event log is the timing: those three generations took 34s, 25s
and 36s against ~10s for every earlier decision in the same task — each one ran
to the cap.

## Change

- `config.py`: new `AgentSettings.max_output_tokens_finish`, default 2048,
  added to `budget_snapshot()` so it is persisted per task like the other
  limits. Surfaced in `config.toml`.
- `loop.py`: `all_steps_complete` is already computed (line 793) *before* the
  decision call. When it holds, the only legal decisions are `finish` and
  `revise_plan`, so the call is budgeted with the finish cap instead of the
  decision cap. Interim decisions are unchanged and stay control-sized.
  `task.budgets.get(...)` falls back to the decision budget so tasks whose
  snapshot predates the key keep running.
- `client.py`: new `TruncatedOutputError(StructuredOutputError)`, raised when
  the document fails to parse *and* `finish_reason == "length"`. Only
  unparseable output counts as truncation — if it parsed, the grammar closed it
  and the decision is whole, so a valid decision is never rejected. The subclass
  keeps existing `StructuredOutputError` handlers working.
- `loop.py`: a truncated decision now produces a repair prompt that says the
  output was cut off and asks for a shorter result, instead of claiming the JSON
  was invalid.

## Notable choices

**Widening the call rather than capping the answer.** The alternative was to
instruct the planner to keep finish results short. Rejected: the length is a
property of what the user asked for — a week with 37 events genuinely takes
~856 tokens to report — and a cap that silently truncates a correct answer is
worse than one that costs tokens.

**Truncation detected by parse failure, not by `finish_reason` alone.** Raising
on `finish_reason == "length"` whenever it appears would reject complete
documents that happen to end exactly at the boundary. Gating on parse failure
targets the observed bug and cannot regress a valid decision.

## Verification

See `build_history/phase4/verification/FINISH_DECISION_TOKEN_BUDGET_REPAIR.md`.
