# Qwen3.8-27B verified as the generation model

- **Date:** 2026-08-14, on peter-sys
- **Trigger:** operator swapped `/root/run-llm.sh` from Qwen3.6-27B to
  Qwen3.8-27B (unsloth UD-Q4_K_XL) earlier the same day, and asked what the
  harness needed to fit the new model.
- **Status: ADOPTED, no harness code change.** Every harness-side assumption
  that was calibrated against 3.6 was re-measured rather than re-derived. Four
  held, one deployment constant moved, and one candidate change was measured
  and rejected on evidence.

The swap itself is deployment, not spec-governed scope: llama-server flags and
the served model are recorded in `run-llm.sh`, which carries the sizing, the
rollback (`/root/run-llm.sh.bak-2026-08-14`) and the sampling change. This
record covers only what the *harness* assumed about 3.6.

## 1. What was re-measured, and why each one mattered

Every item below was a live measurement against `llama-gen.service` at
b10356-0666ad2b2, serving `Qwen3.8-27B-UD-Q4_K_XL.gguf` at `n_ctx` 32768,
2 slots, MTP speculation on.

### 1.1 The json_schema grammar is in force (held)

The failure that made the 2026-08-10 Muse swap invisible was a server that
silently dropped the grammar and returned prose against a schema admitting one
document (`STRUCTURED_OUTPUT_OUTAGE_2026-08-10.md`). The same probe on 3.8:

```
schema: {"answer": {"enum": ["paris"]}}, strict
returned: '{\n  "answer": "paris"\n}'   16 completion tokens, finish_reason=stop
```

Constrained decoding works. `llm/client.py:chat_structured` needs no change.

### 1.2 Thinking is off, so `reasoning_headroom_tokens = 0` is still correct (held)

A plain generation returned `reasoning_content` absent, 35 completion tokens.
The template shipped in this GGUF still honours
`--chat-template-kwargs '{"enable_thinking": false}'`. The headroom added at
`llm/client.py:73` and `:109` is correctly zero.

### 1.3 The chat template no longer drops system messages (held, and now redundant)

`context/assemble.py`'s single-system-message invariant exists because the 3.6
template rendered only the first two system messages and silently discarded the
rest, which made every retrieved memory invisible (DECISIONS 2026-07-13). The
same `/apply-template` measurement on 3.8, three system messages plus a user
message:

```
<|im_start|>system
SYS_ONE
SYS_TWO
SYS_THREE<|im_end|>
```

All three render, merged into one block. **The invariant is kept unchanged.**
It is now belt-and-braces rather than load-bearing, it costs nothing, and
relaxing it would re-open the original defect against any rollback to 3.6.

### 1.4 Cold start is unchanged, so the retry backoff still covers it (held)

`[jobs]` retry backoff spans 56s specifically to outlast a cold start, after
two undelayed attempts killed `task_a86c2e43` inside one. From the 3.8 first
boot journal: service start 13:31:43, first `update_slots: all slots are idle`
13:32:13 — **~30s**, against 32s measured for 3.6 on 2026-08-06. No change.

### 1.5 Structured calls are unaffected by the sampling change (held)

`run-llm.sh` moved `--temp` 0.6 → 0.4 and `--top-p` 0.95 → 0.9. Structured
calls pin `temperature: 0` at `llm/client.py:101`, which is greedy, so the
server's temp/top-p/top-k are inert there. Verified rather than assumed: the
real plan call, five consecutive runs, byte-identical output every time
(229 completion tokens, same 2-step plan, `cached_tokens` 1511).

One caveat observed and *not* diagnosed: an earlier run of the same payload
against a cold prompt cache produced a different — also valid — plan (204
tokens, 3 steps). Greedy decoding is stable within a warm slot; it is not a
guarantee across cache states. This is a llama.cpp property, not a 3.8 change,
and nothing in the harness depends on cross-run identity.

## 2. What moved: prose sampling

`llm/client.py:chat` (the final plain call of every chat turn) sends no
sampling parameters at all, so it inherits whatever `run-llm.sh` sets. That is
the one surface the temp change actually reaches. Measured, same prompt, four
generations each:

| setting | distinct outputs | completion tokens | mean latency |
|---|---|---|---|
| deployed 0.4 / 0.9 | 4/4 | 157, 159, 167, 160 | 3.82s |
| previous 0.6 / 0.95 | 4/4 | 154, 167, 172, 159 | 4.03s |

No degeneration, no repetition, no collapse in variety at the lower
temperature. **No harness change, and specifically no new config knob**: a
`[llm]` sampling section would duplicate a control the deployment already owns
and would add a second place for the two to disagree.

## 3. Measured and rejected: per-request `reasoning_effort`

3.8 adds a per-request `reasoning_effort` knob, and llama.cpp merges request
`chat_template_kwargs` over the server flag (`server-common.cpp:1073-1076`).
`run-llm.sh` deliberately did not bundle it, naming the harness work it would
need: per-call-kind `reasoning_headroom_tokens`. It was measured before being
proposed.

The real planning call (`build_plan_instruction` + `_plan_schema`, the weather
goal, `temperature: 0`), at the deployed 900-token plan cap:

| variant | latency | finish | completion | reasoning chars | plan |
|---|---|---|---|---|---|
| deployed, thinking off | 3.66s | stop | 204 | 0 | valid |
| `enable_thinking` only | 17.85s | length | 900 | 3944 | **none** |
| `reasoning_effort=low` | 15.76s | length | 900 | 3770 | **none** |
| `reasoning_effort=medium` | 14.72s | length | 900 | 3889 | **none** |
| `reasoning_effort=high` | 16.55s | length | 900 | 4036 | **none** |

Every thinking variant spent the entire plan budget on reasoning and returned
an unterminated document — the exact Muse-Glimmer failure mode reproduced on
3.8, and the reason `reasoning_headroom_tokens` exists. Note that the effort
levels barely differ (3770 / 3889 / 4036 chars): **the knob does not
meaningfully throttle reasoning volume**, which is the thing that would have
made per-kind headroom tractable.

Re-run with the Muse headroom (900 + 4096) so the comparison is about plan
quality rather than truncation:

| variant | latency | finish | completion | reasoning chars | plan |
|---|---|---|---|---|---|
| deployed, thinking off | 3.51s | stop | 229 | 0 | 2 steps: `web_search` → `firecrawl.scrape` |
| `effort=low` | 15.52s | stop | 933 | 3530 | 1 step, scrapes a hardcoded `wttr.in/Lisbon` |
| `effort=medium` | 14.73s | stop | 926 | 2813 | 2 steps, equivalent to baseline |
| `effort=high` | 87.45s | length | 4996 | 22580 | **none** |

`low` planned *worse* — it skipped search entirely and invented a specific URL
from the model's prior rather than from a retrieved result. `medium` produced a
plan equivalent to the baseline for 4.2x the latency. `high` did not terminate
inside a budget five times the deployed cap.

**Decision: do not build per-kind reasoning headroom.** There is no measured
quality gain at any effort level, the cost is 4x on the most frequent
structured call, and adopting it would mean raising a global budget to ~4096
tokens for reasoning the deployment does not want. `[llm]
reasoning_headroom_tokens` stays 0 and stays a single scalar. If this is
revisited, the measurement to beat is the table above.

## 4. Prompt probes: the wording still lands

Every clause in `api/routers/chat.py` was shaped against 3.6 by live probe, and
`chat.py:43-51` says so — *"measured against the deployed model, not drafted…
Reword only with fresh evidence."* A model swap invalidates that evidence, and
the offline suite cannot re-establish it, because the fake LLM answers what it
was scripted to answer.

```
.venv/bin/pytest -q -m live tests/live/test_chat_probes.py
3 passed, 1 skipped in 54.77s
```

The fourth probe needs a session whose task has completed, which cannot be
manufactured inside a probe. One was seeded by hand — `sess_bcdd3680`,
`task_f59d56ad`, the Lisbon weather goal — and the probe run against it:

```
NOUS_PROBE_SESSION=sess_bcdd3680 .venv/bin/pytest -q -m live \
  tests/live/test_chat_probes.py::test_a_finished_task_is_reported_on_the_next_turn
1 passed in 33.79s
```

All four defects the probes exist for stay fixed on 3.8: no tool call written
as prose, two tools sequenced rather than batched, a live question starting a
task without deflection or disclaimer, and a finished task's answer reported on
the follow-up turn.

`task_f59d56ad` completed in **57s** (created 01:38:09Z, settled 01:39:06Z)
across 3 actions, so it fell outside `[chat] inline_task_wait_s = 45` and the
turn answered *"It's still running — ask me again in a moment"*. That is the
proven fallback, not a defect, and it is inside the 18–64s range measured on
3.6. One sample does not justify moving the value; it is the first data point
if chat-originated tasks start landing long on 3.8.

## 5. The relevance judge

`[memory] relevance_judge_enabled = true` makes retrieval admission a
generation call (`memory/retrieval.py:161`), so retrieval precision moved with
the model even though the embedding model did not. The 2026-07-12 A/B label set
(`data/injection_judgments.jsonl`, referenced by `eval/relevance.py` and
`eval/review.py`) is **not on disk anywhere on this host**, so an equivalent was
rebuilt from the golden retrieval facts.

**Golden set, 50 probes, 1 target + 5 distractors each:** recall 50/50,
precision 50/50, zero distractor admissions. This is a ceiling test — each
probe contains its answer's keyword — so it proves no gross regression and
little else.

**Precision-sensitive set, 12 cases** built from the three rules
`RELEVANCE_PROMPT` states (advice admits only materially constraining facts, a
bare statement or correction admits nothing, terse values are still answers):
**10/12 clean, 0 forbidden admissions, 2 missed required admissions.**

Both misses are the same shape: *"Who should I bring to the company dinner?"*
and *"Find me a restaurant near home for our anniversary"* did not admit
`Wife is named Sarah`, though the second admitted the city and the diet. The
judge is under-admitting relational facts on social questions. Precision is
clean — nothing irrelevant was ever admitted.

There is no 3.6 baseline for this set, so **the direction is unknown**: it may
be a 3.8 regression or long-standing behaviour that no one had measured. It is
not worth a service swap to find out. Recording it here so the next person has
the baseline this one lacked; the scripts are reproducible from §7.

One borderline case, deliberately not scored: *"Actually my favorite color is
teal now, not cobalt"* admitted the cobalt memory. The prompt says a bare
correction selects nothing, but admitting the fact being corrected is arguably
right for contradiction handling.

## 6. What was not done

- **No harness code changed.** Every candidate change was measured first and
  none survived its measurement.
- **No `[llm]` sampling knob** (§2) and **no per-kind reasoning headroom**
  (§3) — both would add a second control path over something already owned
  elsewhere, for no measured gain.
- **No new offline test.** Nothing here is offline-provable; the fake LLM
  cannot establish any of it.
- The judge cases in §5 were not added to `tests/evals/`. They are a
  model-drift measurement, not a regression gate, and that directory's budget
  is ~10 test functions. If judge drift becomes a recurring question they
  belong there as one parameterized case, not twelve.

## 7. Reproducing this

The measurement scripts were scratchpad tools, not committed. Each is a direct
`POST /v1/chat/completions` against `[llm] base_url`, reusing the harness's own
prompt builders so the shapes are real rather than approximated:

- **plan calls** — `harness.agent.plan.build_plan_instruction` +
  `_plan_schema`, `harness.agent.schema.EXECUTION_CONTRACT`
- **judge calls** — `harness.memory.retrieval.build_relevance_messages`, which
  exists precisely so assembly is testable without invoking the model
- **template rendering** — `POST /apply-template`

The comment updates that accompany this record are in `config.toml`,
`harness/config.py`, and `harness/context/assemble.py`: each had a comment
asserting a 3.6 measurement as current fact.
