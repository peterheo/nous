# Where planner time actually goes (2026-08-08)

Opened from an operator question — "how can we make the planner more efficient
so that it doesn't take as long?" Measured against the live deployment rather
than reasoned from the code: `events` on a copy of `nous_nous_data/harness.db`,
`llama-gen` journal for ground-truth token counts, and controlled probes
against the running server.

Three findings. One is repaired; two need a decision.

## Method

Planner call latency: for each `plan_committed` / `plan_revised` /
`plan_rejected` event, the gap to the preceding event, skipping
`checkpoint_written`, `task_transition`, and `credential_accessed` (bookkeeping
written after the call returns). 98 tasks, 2026-07-25 → 08-08.

Prefill versus decode: `llama-server --verbose` logs `cached n_tokens = N` at
the reuse point and `prompt eval time = T ms / P tokens` per request. Parsed
151 real harness requests, Aug 06 17:00 → Aug 08 00:49, excluding the probe
window.

## Finding 1 — the planner is not slow, it is called at a slow shape

| call | n | median | p90 | total |
|---|---|---|---|---|
| first plan | 93 | 9.1s | 15.4s | 893s |
| plan revision | 74 | 19.6s | 28.7s | 1447s |
| rejected → retry | 35 | 9.8s | 19.9s | 414s |

~46 minutes across 202 calls. Revisions are 62% of it and cost 2.1× a first
plan against the same model and the same schema. 33 of 93 tasks needed 3–4
plans.

The 2.1× is not the model thinking harder. It is context: receipts run to a
p90 of 1281 tokens each against a 12-deep observation window, p90 6060 and max
11798 tokens of receipts per task, and a revision carries all of it.

## Finding 2 — 65% of model time is prefill, and reuse is 30% (repaired)

Across all 151 requests: prefill 507s, decode 269s. Median re-prefill 2473
tokens, p90 8026, p99 17727. Median cache reuse 30%.

`assemble_agent_context` puts `[TASK STATE]` at message index 1, ahead of
prior-task context, retrieved memory, and the observation stack. It carries
`task.status`, `budget_remaining`, and each step's `status`, so it changes
after every tool call and every step completion. llama-server reuses KV by
longest common prefix, so the prefix breaks there and everything behind it is
re-read every call.

`tests/unit/CLAUDE.md` invariant 4 already states the rule — *"the stable
prefix is byte-identical across neighboring turns when the stable state has not
changed"* — and `context.py:153` states it again for the instant block. It was
never asserted for the agent context, and the agent context violates it.

Probe against the live server, 8839-token prompt, controlled sequence:

| change | re-prefilled | cost |
|---|---|---|
| none (identical prompt) | 4 tok | 0.18s |
| tail block only | 516 tok | 0.81s |
| index-1 block (current shape) | 8839 tok | 7.48s |

Block sizes from `plan_steps`, 167 plans, decide the repair shape:

| block | median | p90 | max |
|---|---|---|---|
| full `[TASK STATE]` plan block | 196 tok | 335 | 523 |
| volatile subset (`step_id` + `status`) | 23 tok | 37 | 49 |

Splitting therefore beats relocating the whole block on its own merits, not
only on amendment scope: moving all of `[TASK STATE]` to the tail puts ~200
tokens of static plan text into the volatile region on every call, while
splitting moves ~23. It is also the narrower amendment to §6.2, which fixes
the order and requires the plan/step block not be truncated.

Not a factor, checked: observation-window eviction. Only 1 of 90 tasks exceeded
the 12-deep window, so the block is append-only in practice.

### Repair and verification

`[TASK STATE]` keeps the goal and the plan's shape; a new `[TASK PROGRESS]`
block carries `status`, per-step status, and `budget_remaining` to the tail
beside the instant. §6.2 amended; `active_step_hint` already named the active
step in the instruction, so nothing read the moved fields positionally.

Head-to-head against the live server on a real assembled context (4.3k tokens,
one iteration of change — a tool call spent and a step completed):

| shape | re-prefilled | cost |
|---|---|---|
| volatile state at index 1 | 3749 tok | 3.26s |
| volatile state at the tail | 516 tok | 0.72s |

88% reuse, 2.54s saved per iteration at this size and proportionally more at
the live p90 of 8k. The 516 tokens are the progress block, the instant, and the
instruction — the only things that actually changed.

## Finding 2b — hoisting the planning rules: tried, measured, reverted

Once the volatile boundary moved, the 1504-token static planning instruction
was the only large block left behind it, and the prefill case looked decisive:

| planner call | re-prefilled | cost |
|---|---|---|
| rules in the trailing instruction (shipped) | 4934 tok | 4.17s |
| rules hoisted into the cached system block | 516 tok | 0.75s |

Reproducible across runs. It costs far more than its own 1504 tokens because
this model is hybrid-recurrent: llama.cpp cannot rewind to an arbitrary
divergence, only to a saved context checkpoint, so static text after the
boundary both re-prefills itself and pushes the divergence away from where
checkpoints sit.

**Rejected on an A/B against the deployed model.** Twelve real goals, identical
rules, identical schema, identical allowlist — only which message carried them:

| arm | plan steps | rule violations |
|---|---|---|
| trailing (shipped) | 19–22 | 0 |
| efficiency rule alone left trailing | 24 | 0 |
| fully hoisted | 29, both runs | 0 |

Violations were scored on what each guidance block exists to enforce: evidence
on observational criteria, a validator on deterministic ones, evidence roots,
HTTP envelope shape, and asserted criteria on a mutation step. None regressed.
What regressed was concision, which `_EXECUTION_EFFICIENCY_GUIDANCE` governs.

An extra plan step costs a decision call (8–14s). At ~0.83 extra steps per task
that outweighs ~5.8s of prefill saved per task, and it spends `max_steps` —
already 5 of 22 budget deaths. Reverted; `assemble_agent_context` carries no
parameter for it.

## Finding 3 — the tool schemas change faster than the block they ride in (repaired)

56 of 151 requests were fully cold — no reuse at all. 46 were agent-sized (>3k
tokens) and burned 239s of the 507s total prefill.

**First hypothesis, disproved:** slot contention. `--parallel 2` gives two
slots while the harness rotates several prompt families through them (relevance
judge, agent context, extraction, answer distillation, contradiction), so they
looked like they must evict each other. They do not. This build enables the
prompt cache — `prompt cache is enabled, size limit: 8192 MiB` and `idle slots
will be saved to prompt cache and cleared upon starting a new task` — so slot
state survives eviction in host RAM and reuse spans far more families than
there are slots. A controlled probe rotating three distinct families over four
iterations on the live server held 74–83% reuse throughout, with only the first
sight of each family cold. **No `--parallel` change is warranted**, and the
recurrent-buffer cost of a third slot would have bought nothing.

**Actual cause,** and the same class of fault as Finding 2 one block earlier:
content that varies faster than the block it rides in. `graph.py:429` passes
`registry.schemas(step.tools)` — the *active step's* tools — into the leading
system message, and `plan.py` passes the goal-wide allowlist. So message 0
changes at every step transition and again at every planning call, and a change
inside message 0 leaves nothing to reuse.

The window contains 14 `plan_committed`, 8 `plan_revised`, and 29 activated
steps: 51 distinct system-block shapes against 46 observed fully-cold
agent-sized requests. One cold prompt per shape, as predicted.

### Repair and verification

The obvious repair — full registry schemas in the cached prefix, step-allowed
subset named at the tail — was rejected: it trades a deliberate prompt-level
guard for cache reuse. Keeping the callable set step-scoped and moving the
*block* to the tail, immediately before `[TASK PROGRESS]`, gets the same reuse
and changes no authority. `tools/gateway.py:190` was already the enforcement
boundary and is untouched. The informational capability catalog stays in the
leading block, being goal-scoped rather than step-scoped.

| step transition, 2.1k fixture | re-prefilled | reuse | cost |
|---|---|---|---|
| schemas in message 0 | 1812 tok | 14.6% | 1.77s |
| schemas at the tail | 524 tok | 75.4% | 0.84s |

Live, these transitions were fully cold — the 46 cold agent-sized requests
averaged ~5.2s of prefill each, so the saving grows with context size.

Behavior checked before landing, which Finding 2b made non-optional: six
decision fixtures spanning search, fetch, calendar read, calendar write and
file read, run through both shapes, produced identical decisions — no
out-of-step tool call, no invalid decision.

**The rule that reconciles Finding 2b with this one:** tool schemas are
reference data the model looks things up in, and reference data may move for
cache reasons; the planning rules are instructions, and position is part of how
an instruction works. Measure before moving anything the model is told to obey.

## Finding 4 — checkpoint granularity is bounded by host memory, not by a flag

Probed because Finding 2b's cost is a checkpoint-placement effect: if a
checkpoint sat near the divergence, the same saving would arrive without
touching the prompt, which is the behavior-neutral version of the idea the A/B
rejected.

The flags exist — `-cms/--checkpoint-min-step` (default 8192 tokens),
`-ctxcp/--ctx-checkpoints` (default 32 per slot), `-cram/--cache-ram` (default
8192 MiB). The memory does not:

```
cache state: 7 prompts, 7648.861 MiB (limits: 8192.000 MiB, 32768 tokens)
alloc: - making room for prompt cache entry, removing oldest entry (1667.607 MiB)
get_availabl: prompt cache update took 625.58 ms
```

The prompt cache already runs at its ceiling and evicts, and each cache update
costs 625–826 ms. The host is 15,396 MB with 2,902 available and 11,451 MB in
swap (cold — `vmstat` shows si/so at ~0 in steady state, so it is not
thrashing). Checkpoints are recurrent state rather than a KV slice, so each one
costs ~150–165 MiB whatever its position: covering an 8k context at 512-token
granularity is 16 × 160 MiB = 2.6 GB per slot, 5.1 GB across two.

**No flag change is affordable at 15 GB.** Finer spacing would create more
~160 MiB entries competing for memory that is already oversubscribed. The
expected return if it were affordable is ~2.8s per *planning* call and close to
nothing per decision call, which after Finding 2's repair already re-prefills
only 516 tokens — roughly 8 minutes a fortnight, third behind Finding 3 and the
dead evidence paths, both of which are free.

Untested and affordable today: rebalancing rather than enlarging — `-cram 4096`
with `-cms 1024` and `-ctxcp 8` (8 × 160 MiB = 1.3 GB per slot) fits the
current budget and would measure whether finer rewind points actually recover
the 2.8s before any memory is bought. Needs a `llama-gen` restart.

## Finding 5 — dead evidence paths, the worst tail driver (repaired)

Not a prefill problem at all, and the largest effect on how slow Nous *feels*.

| tasks | n | median | p90 |
|---|---|---|---|
| hit a dead/unresolvable evidence path | 14 | 170s | 364s |
| did not | 84 | 43s | 268s |

Half the affected tasks failed, against a quarter overall; 54 refusals came from
this cause. The refusal details name the paths: `mcp_result.event_id` (15),
`mcp_result.id` (6), `output.body.status_code` (5), `output.body.results` (4),
`mcp_result.events` (4), `mcp_result.text` (3).

Projecting the 241 stored receipts shows every one of those had a correct
sibling already recorded: `mcp_result.event` for `gcal.create_event`,
`mcp_result.results` for `gcal.list_events`, `output.status_code` for HTTP
tools, `mcp_result.results.0.text` for exa. The planner was guessing at
information the system already held, and the 444-token envelope guidance in the
instruction was not enough on its own.

Repaired by offering, per callable tool on planning calls only, the paths that
tool has actually produced — reusing `resolvable_paths`, the same projection the
dead-path refusal offers. Measured twice on the live model against the real
observed shapes:

| arm | dead paths | resolvable |
|---|---|---|
| without the offer (run 1 / run 2) | 3 / 4 | 5 / 4 |
| with the offer (run 1 / run 2) | 1 / 2 | 8 / 6 |

608 tokens, on planning calls only. Writing the adversarial test found a
pre-existing hole in the shared projection: `_PATH_SEGMENT` was unbounded in
length, so a credential-shaped key passed the charset test intact and would
have rendered — in the refusal path too, which has been offering server-chosen
key names since the dead-path repair. Segments are now length-bounded and
secret-screened.

## Finding 6 — after the repairs, call count is the lever and it is nearly spent

Re-measured on the deployed system across two live tasks, 55.2s wall:

| | time | share |
|---|---|---|
| agent model calls (11) | 40.8s | 74% |
| judge and other model calls (4) | 4.8s | 9% |
| everything else — tools, store, queue, checkpoints | 9.6s | 17% |

Ruled out by measurement rather than assumption: retrieval is genuinely reused
(`cached=True` on every call after a task's first), and the worker polls at
0.25s, so neither explains the 17%.

Two candidate levers were measured and **both declined**.

**Skipping the final `complete_step`.** A one-tool task spends four agent calls
— plan, call_tool, complete_step, finish — and `finish` already performs the
same semantic sufficiency check that `complete_step` exists for. But those calls
decode only 13–44 tokens: 1.70s across the four in this sample. Their prefill,
10.34s, is the newly-arrived tool observation, which whichever call comes next
pays either way. The real saving is roughly **0.4s per step, ~3% of a task**,
not the 25–30% that counting calls suggests. Against it: `graph.py:488` guards
premature finish and `graph.py:544` refuses finish while any step is incomplete
— the gate CLAUDE.md records as having let `completed_steps: []` land beside
five real calendar writes. Bad trade; not built.

**Trimming the trailing planning instruction.** Re-prefill against trailing
instruction size, same fixture, is sharply non-linear — the checkpoint effect
from Finding 2b seen from the other side:

| instruction | re-prefilled | cost |
|---:|---:|---:|
| 1504 tok | 2770 | 2.49s |
| 1128 tok | 2487 | 2.28s |
| 752 tok | 2195 | 2.04s |
| 376 tok | 516 | 0.78s |
| 75 tok | 288 | 0.62s |

The cliff between 752 and 376 is where the divergence starts landing on a usable
checkpoint — and it is fixture-specific, not a stable threshold, since checkpoint
positions depend on prior prompts. Reaching it means cutting three quarters of
the planning rules, which Finding 2b showed changes plans. A *conservative* trim
— dropping the prose the observed-path offer now supplies concretely — came to
108 tokens, 1504 → 1396, about 0.09s per planning call. Reverted: not worth
touching rules with demonstrated behavior sensitivity for 0.3% of a task.

**What is actually left**, in order: the content-fetch failure rate (firecrawl
36%, exa 21%, n=39/38 — every failure buys a whole extra iteration, and nothing
else fails above 2%); and fetch receipts, whose p90 is 5395 tokens and which
ride every subsequent call of their task. `output_limit_bytes` is 200,000 —
about 50k tokens, so it never binds and the 24k context budget is what actually
constrains. Capping content fetches nearer the budget would cut prefill on
exactly the slowest tasks, but it trades against the answer quality those bytes
exist for, so it is a design question rather than a tuning one.

## Repaired here — the grammar now refuses what commit rejects

16 of the 35 retries were `P2_EVIDENCE_REQUIRED`: an `observational` criterion
with no `evidence`, a shape `PLAN_SCHEMA` permitted because `validator` and
`evidence` were optional members of one criterion object, while plan-commit
rule 2 required each for its class.

The criterion is now a `oneOf` over the three verification classes. Commit is
unchanged and remains the enforcement boundary — the grammar is enforced by
llama.cpp, which this project does not own. A closure test derives the minimal
criterion each branch permits and requires commit to accept every one, so the
two artifacts cannot drift.

Live verification: `_plan_schema()` with a real tool allowlist compiles under
`response_format json_schema` with `strict: true`; a real planning call
returned a three-step plan whose every criterion carried its class's field
(prompt 1240 tok / 1.4s, 315 generated / 4.7s).

Recorded in `DECISIONS.md` and `BUILD_SPEC_PHASE3.md` §6.3.
