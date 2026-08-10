# Structured-output outage — an unannounced model swap on port 11235

- **Date:** 2026-08-10, on peter-sys
- **Trigger:** operator report, *"Nous just failed."* `task_60e1b620`
  ("Hi Nous, what's the weather for today?") died in planning with two
  `P0_STRUCTURED_OUTPUT` rejections and zero revisions spent.
- **Status: RESOLVED.** `llama-gen.service` restored, harness rebuilt with two
  repairs, end-to-end task verified live (§5).

## 1. What happened

`llama-gen.service` (Qwen3.6-27B) exited cleanly at 14:07:03 EDT / 18:07 UTC.
Seven seconds later a hand-started `llama-server` took port 11235 serving
`Muse-Glimmer-30B-UD-Q4_K_XL` with `--spec-type draft-dflash`. It was started
by a different Claude Code session — its log was open at
`/tmp/claude-0/-root/bea474c3-…/scratchpad/muse-server.log`, which is how the
server's own slot parameters were read. The swap is recorded in no spec,
config, or build record. `[llm] base_url` names only the port, so the harness
followed it without noticing.

The task arrived 12 minutes into that window:

```
18:19:34  task_created        "Hi Nous, what's the weather for today?"
18:19:40  degraded_retrieval  reason=judge_error
18:20:06  plan_rejected       P0_STRUCTURED_OUTPUT
18:20:30  plan_rejected       P0_STRUCTURED_OUTPUT
18:20:30  task_transition     planning → failed
```

## 2. Three faults, found in this order

**Fault B (found first, real but not sufficient) — reasoning consumed the
token budget.** `run-llm.sh` carries
`--chat-template-kwargs '{"enable_thinking": false}'`; the manual command
omitted it. A thinking model bills reasoning to the same `max_tokens` as the
answer. Replaying the *real* plan prompt for the failed task:

| `max_tokens` | finish_reason | completion tokens | content |
|---:|---|---:|---|
| 900 (the deployed plan cap) | length | 900 | empty |
| 2000 | length | 2000 | empty |
| 4000 | stop | 2794 | 645 chars, valid |

The plan document itself is ~165 tokens; the 900-token cap was never the
constraint on content, it was spent on thinking before content began. Across
four real goals reasoning ran 5027–12050 characters (worst completion 3228
tokens); a one-field judge call spent 685. Setting `enable_thinking: false`
per request did **not** help — this model's template ignores the kwarg.

**Fault A (the fatal one) — the server silently dropped the JSON-schema
grammar.** For a request carrying `response_format: json_schema` the server
logged `"grammar":""`, with `chat_format: peg-native`,
`reasoning_format: deepseek`. The Qwen server populated that field with a full
JSON grammar for the same request shape. Decisive probe — a schema admitting
exactly one document:

```json
{"required":["zzz_marker"],"additionalProperties":false,
 "properties":{"zzz_marker":{"type":"string","enum":["ONLY_THIS_VALUE"]}}}
```

returned the prose `The capital of France is Paris.` A six-sample run against
a one-field judge schema (`additionalProperties: false`, required
`["relevant"]`) returned `{"query_id": 0, …}` every time — a field the schema
forbids. llama.cpp could not derive a grammar from this model's chat template
and dropped the constraint instead of erroring.

This is unfixable inside the harness. `llm/client.py` requires strict
structured output and "never parse JSON out of prose" is a hard rule; with no
grammar every structured call is unconstrained and conforms only by luck.
Raising budgets could not have made this deployment correct.

**Fault C (diagnostic) — the mislabel.** `agent/plan.py` caught
`TruncatedOutputError` under the broader `except StructuredOutputError`, so a
truncation was recorded as `P0_STRUCTURED_OUTPUT`, "structured output did not
match the schema". The schema was never reached. `agent/graph.py:598` already
made this distinction for the decision loop; the planner did not, so the audit
named the wrong subsystem and the one lever that mattered — the token cap —
appeared nowhere.

## 3. Repairs

| Change | File | Why |
|---|---|---|
| `reasoning_headroom_tokens`, added on top of every output budget at the one structured boundary | `harness/config.py`, `harness/llm/client.py` | Kept separate from the content budgets deliberately: `max_output_tokens_plan` doubles as the `P4_TOKEN_BUDGET` limit on how long a plan may *be* (`agent/plan.py:615`), so inflating it to fit reasoning would have silently licensed longer plans. Applied to the plain path too, where truncation is silent — no exception, just an answer that stops mid-sentence. |
| `P0_OUTPUT_TRUNCATED` branch before the `StructuredOutputError` one | `harness/agent/plan.py` | Carries the cap in the payload for the operator and names the model's only lever, a shorter plan. No spec enumerates the plan rule ids, so this is not a spec deviation. |
| Value set to 0 with the measurements recorded | `config.toml` | Inert on this deployment — Qwen runs with thinking disabled — but 4096 is the measured starting number if a thinking model is ever served here again. |

Nothing was removed.

Tests: `tests/integration/test_agent_flow.py::test_a_truncated_plan_is_recorded_as_truncation_not_as_a_bad_schema`
went red first with the exact production payload
(`{'reason': 'structured output did not match the schema', 'rule_id': 'P0_STRUCTURED_OUTPUT'}`),
and `tests/unit/test_model_interface.py::test_reasoning_headroom_is_added_to_a_budget_never_taken_out_of_it`
asserts the wire payload at both call sites and that zero headroom leaves a
request byte-identical to a non-thinking deployment's.

## 4. Restoration

The manual server was stopped (`SIGTERM`) and `llama-gen.service` started. The
other session was not reachable via `ListAgents`, so no notice was possible —
the GPU cannot hold both models. Same probe, after:

```
CONTENT: '{\n  "zzz_marker": "ONLY_THIS_VALUE"\n}'    finish=stop, 22 tokens
```

## 5. Live verification

`task_a9f3c345`, same goal as the failure, after `docker compose up -d --build nous`:

```
15:02:23 planning → 15:02:43 running → 15:03:04 completed
spent: steps 4, tool_calls 2, revisions 0, failures 0
result: a real Falls Church VA forecast, 95°F, heat advisory
```

Offline suite 662 passed, `ruff check` and `ruff format --check` clean.
Live ceremonies 6 passed, 3 skipped, 1 failed (§6).

## 6. Two findings left open, neither caused by this incident

- **`test_embeddings_are_stable_across_two_calls` fails under load.** Same text
  embedded twice differed in 994/1024 elements, max absolute difference
  7.9e-05, against a 1e-6 tolerance. At rest the server is bit-identical across
  three calls. `llama-embed` runs `--n-gpu-layers 0`, so it competes for CPU
  while `llama-gen` generates; the deviation is consistent with reduction-order
  nondeterminism under contention, not a configuration change. Magnitude is far
  below anything that reorders retrieval, but the invariant the test states is
  real and currently only holds on an idle machine.
- **Three dead jobs from 2026-08-06** (`task_a86c2e43`: one `extract`, one
  `agent_step`, both 2 attempts) are why `/health` reports `degraded`. They
  predate this incident and were left untouched.

## 7. What this cost, and the cheapest signal that would have caught it

The harness dialed a port and got a different model, a different tokenizer, and
no grammar, and the only symptom was a plan rejection naming the schema. The
gap is that nothing on the harness side asserts *which* model answered or that
the grammar constraint is in force. A single startup or health probe sending
the one-document schema above and checking the response equals it would have
turned a 40-minute diagnosis into one line in `check-nous.sh`. Not built here —
it is a new capability and belongs to its own decision.
