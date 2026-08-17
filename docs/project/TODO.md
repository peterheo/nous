# TODO

Open work items with their evidence, newest first. **Not normative**: no
MUST/MUST NOT authority, no stop-line amendments, nothing here licenses building
ahead of a spec's entry gate. It is a worklist, and an item leaves it by being
done, by moving to `RISKS.md` as a consciously accepted risk, or by being
recorded in `DECISIONS.md` as deliberately declined.

Distinct from its neighbours: `RISKS.md` holds risks accepted and not forgotten,
`PROGRESS.md` records what happened. This holds what has not happened yet.

## From the vLLM adoption (2026-08-17)

Full record: `build_history/operations/VLLM_TRIAL_2026-08-17.md`.

### 1. A volatile fact is stored as durable and never expires

**The only item here that produces a wrong answer to the user's face.**
Diagnosed 2026-08-17; the diagnosis moved it, and the mechanism repair is now
blocked on one operator decision.

Full measurement:
`build_history/phase8/planning/PHASE8_ENABLEMENT_EVIDENCE_2026-08-17.md`.

`weather.barcelona.current` reads "Barcelona, Catalonia, Spain current weather is
84°F …", written 2026-08-14, `validity_class = 'durable'`, no `valid_until`, no
`expires_at`, no `lifecycle_valid_until`, `active`, not tombstoned. Three-day-old
weather retrievable as current. It does not reproduce on vLLM, which starts the
task — the probe passes on the server in use, and the defect is still there.

What the count asked for turned up:

- **All 400 memories carry `validity_class = 'durable'`.** Not most: all.
  `memory/extraction.py:400` hardcodes the class and skips `assign_validity`
  entirely while `[lifecycle].enabled = false`. Nothing is misclassifying —
  nothing is classifying.
- **59 live rows are point-in-time readings that are already false** (58
  weather, 1 air quality), all `external_document`, all retrievable today.
- **The external ingest path carries no validity class at all, enabled or
  not.** `INGEST_EXTRACTION_SCHEMA` (`ingest/pipeline.py:20`) has no
  `validity_class` field, and `write_external_candidate_in_transaction`
  (`store/memories.py:680`) accepts none — the insert takes the column
  defaults. Phase 8's classifier is wired into the *conversational* extraction
  path only.

**So enabling `[lifecycle]` would not have prevented one of these rows, and will
not prevent the next.** That was the assumption this item was written under and
it is wrong.

Measured, so the repair is not guesswork: given the enum, the model returned
`volatile` on **12 of 12** point-in-time spans, while the deterministic date
rules matched **0 of 20** — they only parse "until <date>" and "for the next N
days". The field would work if the ingest call asked for it.

**Mechanism repaired 2026-08-17** on operator direction, as an augment: the
validity field now reaches the ingest path (`ingest_extraction_schema`,
`contain_response(lifecycle_enabled=...)`, `_classified`, and two defaulted
parameters on `write_external_candidate_in_transaction`). Recorded in
`DECISIONS.md`; eight new tests, red first; offline suite 824 green; verified
live through the real prompt and schema, where a page carrying both kinds
produced `barcelona.weather.current` → `volatile` with a horizon and
`barcelona.geography.status` → `durable` with none.

**Still open, and the item stays here until both are closed:**

1. It changes nothing until `[lifecycle].enabled` is `true` — see 1b.
2. The 59 rows already written are untouched by any classifier fix. The operator
   directed on 2026-08-17 that they stay; retiring them is a separate data
   action through `DELETE /memory`.

Also owed before the switch could ever be flipped, from the same memo: the
28-day tenure gate is met on **2026-08-19** on the entry memo's own anchor
(25.93 days today; the count gate is met at 310 against 100);
`volatile_horizon_days = 30` is contradicted by the corpus (superseded rows
close at a median of 0.02 days, p90 5.84) and should be replaced; and
`seasonal_horizon_days`, `staleness_halflife_days`, and `digest_max_items`
cannot be confirmed against a corpus in which nothing has ever been anything but
durable.

### 1b. Three lifecycle thresholds are still unconfirmed, and a report is owed

`[lifecycle].enabled = true` as of 2026-08-17 (DECISIONS.md), so the waiver's
re-validation duty is discharged and `volatile_horizon_days` is replaced, 30 → 7.
What did not close:

- `seasonal_horizon_days` (180), `staleness_halflife_days` (90), and
  `digest_max_items` (20) are **retained provisional, not confirmed** — nothing
  in the corpus could exercise them. Revisit once the lifecycle has actually run;
  the half-life should be re-derived *from* the horizon, since 90 against 7 can
  never do meaningful work before the sweep's status flip overrides it.
- The **posture-report regeneration** owed since 2026-07-24 "at the next
  version-update ceremony" is still owed.
- The 28-day duration gate was **waived a second time**, short by two days on the
  entry memo's anchor. Recorded, not met.

### 2. `TOOLS_OFFERED_CLAUSE` priming asymmetry — MEASURED AND FIXED 2026-08-17

Kept here until it lands in `PROGRESS.md`. The asymmetry was real and far
larger than the one that motivated the search: on `auto_task = false` turns
three of four captured control payloads sat **9 to 12 nats** deep in
`call_tool`, against the 0.125-nat margin that produced the original defect —
including "what time is it", which the turn's own CURRENT INSTANT block already
answers. Naming `respond` in the clause is worth 5 to 11 nats and fixes that
probe.

Position turned out to be load-bearing and was measured rather than chosen:
naming `respond` first, mid-clause, or as a bare sentence at the front each
*regressed* the `auto_task = true` world, flipping "what is 17 times 23" back to
`call_tool`. Appending it last is the only placement that loses no probe in
either world. Numbers and method are in the comment above the clause
(`harness/api/routers/chat.py`) and pinned by
`tests/unit/test_context.py`. **Not yet live-verified against the deployed
container** — the change is in the working tree only.

<details><summary>Original entry</summary>

2026-08-17 established that **naming an action by its literal schema spelling
primes that token at the decision position** — measured at ~3.9 nats, and enough
to flip a decision that sat at a 0.125-nat margin. `AUTO_TASK_CLAUSE` was
repaired by naming `respond` alongside `start_task`.

`TOOLS_OFFERED_CLAUSE` (`harness/api/routers/chat.py:66`) still names
`call_tool` and `call_tools` with nothing naming `respond`. On turns where
`auto_task` is off, the repaired clause is absent, so `respond` is again the one
action never named while two others are.

Unmeasured, and worth measuring rather than assuming: the same asymmetry produced
a real defect once. There is corroborating evidence it bites — under the old
clause, "What is 17 times 23?" chose `call_tool`, and under the repaired one it
chose `respond`.

The rig is cheap now the method is known: capture a real control payload, swap
only the clause text, and read `logprob(respond) - logprob(call)` at the decision
token. Do not "fix" it from theory — on this exact problem, arguing with the
model measured worse (-0.750) and so did shortening the clause (-3.000).

</details>

### 3. Whether the clause repair also moved llama.cpp is untested

The fix was accepted on vLLM: 8/8 probes, all four chat probes green. llama.cpp
was not re-measured against the *weather* case, so it is not known whether the
repair made it more willing to answer from the stale memory in item 1, or whether
that memory alone accounts for it.

This matters because **llama.cpp is the rollback path**. `systemctl start
llama-gen` is the documented recovery from a vLLM problem, and it should not
quietly recover into a different defect. Needs a captured payload for the weather
turn, then the same clause A/B on that engine.

### 4. Prefill measured on vLLM; the llama.cpp baseline is still unre-measured

Only decode was compared at adoption: **82.9 tok/s against llama.cpp's measured
61.3**, +35%. Prefill is roughly half this deployment's model time — the agent
loop re-reads a large context every iteration — so a decode-only comparison
overstates the end-to-end win.

**vLLM prefill, measured 2026-08-17: 1224.3 tok/s** (median of 3, min 1222.8,
max 1225.9, warmup discarded). Method: the standing 23,122-token prompt, sized
to exactly that many tokens by the server's own `/tokenize`, `POST
/v1/completions` with `max_tokens: 1`, wall-clock, fresh random text every run so
no prompt cache can be hit (vLLM logs `enable_prefix_caching=False` here anyway —
hybrid architecture). Lands just above the upstream repo's ~1210.

What is left is the **other half of the comparison**: llama.cpp was not
re-measured, because doing it means `systemctl stop vllm-gen && systemctl start
llama-gen` and taking the live generation server down for the run. The 1254
tok/s it is being compared against is *read, not measured* — it comes from
`run-llm.sh`'s 2026-08-08 `--ubatch-size` tuning note (1228 → 1254), on an
unrecorded prompt and before the 2026-08-14 model swap. That is precisely the
error the trial itself warned about, where the decode baseline was nearly
published as +48% against a stale 56.0.

So the honest reading today is **prefill is roughly at parity** — 1224 against a
figure of 1254 that may not survive re-measurement — and therefore the +35%
headline does not carry end-to-end. Run
`/root/qwen-serving/bench/prefill_bench.py http://localhost:11235 llama.cpp` against llama-gen
to close it; the script also prints llama.cpp's server-side `timings.
prompt_per_second` alongside the wall-clock number.

### 5. unsloth studio no longer fits beside the generation server

vLLM sits at **22908 MiB of 24576**, leaving ~1.2 GiB. `/root/run-llm.sh` was
explicitly tuned to leave headroom *because* the GPU is shared with unsloth
studio, and vLLM's preallocated pool does not yield it.

Not a defect — a consequence of adoption that has not been decided. The options
are lowering `--gpu-memory-utilization` below 0.90 (the upstream repo warns
against raising it, and says nothing about lowering; its MTP decode path OOMs
above 0.90), stopping vLLM while training, or accepting that the two no longer
coexist. If the answer is the third, it belongs in `RISKS.md` rather than here.

### 7. The relevance judge has been dead since the vLLM swap — one schema keyword

**Found 2026-08-17 while verifying the lifecycle deploy**, and unrelated to it:
`/health` reported the last LLM call `ok=False`, and the store holds **106
`degraded_retrieval {"reason":"judge_error"}` events** — from well before that
deploy, back to the vLLM adoption the day before.

Isolated to a single keyword. `_relevance_schema` (`memory/retrieval.py:146`)
emits `uniqueItems: true` on `relevant_memory_ids`. Posted to vLLM with
`strict: true`, that schema returns **HTTP 500** with an empty error message;
the byte-identical schema with only `uniqueItems` removed returns a correct
answer. Confirmed by A/B on the live server, and reproduced identically with
`[lifecycle]` on and off, so the lifecycle fields in the judge payload are not
involved. llama.cpp accepted it, which is why this shipped unnoticed.

The judge fails open by design — the budgeted pre-judge candidates inject
unjudged, which is the right call and is why nothing user-visible broke. The
cost is that **every retrieval since the swap has run unjudged**: precision
only, no correctness alarm, and no test caught it because the fake model never
sees the schema.

Two things to decide together, so this does not come back as a third engine
surprise:

1. Whether to drop `uniqueItems` (the array is built from a set-membership
   check at `retrieval.py:206` — `admitted` is a `set`, so uniqueness is not
   load-bearing on the reading side) or to keep it and stop sending it under
   `strict`.
2. Whether any *other* structured schema in the harness carries a keyword vLLM's
   backend rejects. `CONTROL_SCHEMA` and `DECISION_SCHEMA` were checked during
   the trial and are fine; the extraction, ingest, and judge schemas were not.

### 6. Standing maintenance: the vLLM patch must be reapplied after any upgrade

**Verified present 2026-08-17** on the running install: `qwen3_5.py` carries
`quant_config=self.quant_config` and `qwen3_5_mtp.py` carries
`quant_config=vllm_config.quant_config`, both with the `prefix=maybe_prefix(...)`
line, matching the patch hunk for hunk. Installed vLLM is 0.27.1, the version the
patch is written against. This item never closes — it is the check itself.


`patches/qwen3_5-embed-quant.patch` wires vLLM's quantized-embedding kernel into
the `qwen3_5` model code and its MTP draft module. It is written against **vLLM
0.27.1** and is applied to the installed package in
`/root/qwen-serving/venv/lib/python3.12/site-packages/vllm`, so any reinstall or
upgrade silently drops it.

Without the second hunk, single-user mode fails to load at all. Without the
first, the embedding table is read unquantized — which is a throughput and VRAM
regression with no error. Verify both hunks after any upgrade:

```
grep -A4 'self.embed_tokens = VocabParallelEmbedding' \
  /root/qwen-serving/venv/lib/python3.12/site-packages/vllm/model_executor/models/qwen3_5{,_mtp}.py
```
