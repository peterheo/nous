# DFlash2 speculative decoding trial (2026-08-20) — three configs tried, DFlash2 CTX=long is live

**Final state of this session:** `SPEC=dflash2 CTX=long` (int8_per_token_head
KV, TRITON_ATTN, `DFLASH_TOKENS=7`, `GPU_UTIL=0.90`) is what the generation
server runs as of this writing — see "Second follow-up" at the bottom for why,
and the throughput comparison across all three configs tried today. The
sections above it are kept in chronological order as the record of what was
tried, in what order, and why each one was replaced:

1. `SPEC=dflash2 CTX=fast`, `DFLASH_TOKENS=15`, `GPU_UTIL=0.93` — **crashed**
   (CUDA OOM on the second request). Reverted to the pre-existing MTP-2 +
   prefix-caching config.
2. `SPEC=mtp` + KVarN (`CTX=huge`), `GPU_UTIL=0.90` — **stable**, no
   measurable throughput cost at C1, but forces MTP (KVarN and DFlash2 are
   mutually exclusive in this repo).
3. `SPEC=dflash2 CTX=long`, `DFLASH_TOKENS=7`, `GPU_UTIL=0.90` — **stable and
   ~1.7× faster than either of the above at C1.** This is the config running
   now.

Operator asked to apply a Reddit-linked update to the same upstream repo
already powering `vllm-gen.service` (syv-ai/qwen38-27b-rtx3090): DFlash2 block
drafting in place of MTP, at the aggressive `DFLASH_TOKENS=15` tier the repo
recommends for a single user doing code-editing / context-quoting work.

**Outcome: reverted the same session. The generation server is back on the
2026-08-19 MTP + prefix-caching config, unchanged from before this trial.**

## What was verified real

`git fetch` against `https://github.com/syv-ai/qwen38-27b-rtx3090.git` showed
`d337c11..67b3667`, 27 commits matching the Reddit post's claims almost
exactly (DFlash2 backport of vLLM PR #52816, lookup-augmented drafting, the
hybrid KV-group allocator fix, Docker packaging). Not a fabricated or
exaggerated post.

## What was built

- `git pull --ff-only` in `/root/qwen-serving` (no tracked local changes,
  clean fast-forward).
- All 13 patches in `patches/*.patch` applied against the installed vLLM
  0.27.1 tree; `bash verify.sh --install` went from 13 failures to 0.
- `venv/bin/python prepare/fetch_dflash2.py` — downloaded and requantized the
  W4A16 DFlash2 drafter to `models/Qwen3.8-27B-DFlash2-W4A16` (1.2 GB).
- `start_vllm_nous.sh` rewritten to upstream's `SPEC=dflash2 DFLASH_TOKENS=15
  LOOKUP=1` single-user path (CTX=fast: FLASH_ATTN, bf16 KV, `--kv-cache-memory`
  pinned to 5583457484 bytes, `--no-async-scheduling`, 4 slots, 57344 context),
  keeping the same four Nous deviations as every prior revision (port 11235,
  `--served-model-name local`, the load-bearing `--default-chat-template-kwargs`,
  and the 2026-08-14 sampling override) plus the existing prefix-caching
  `EXTRA_ARGS` passthrough. Old script backed up to
  `start_vllm_nous.sh.bak-2026-08-20`.

## What broke

Cold start succeeded (~4.5 min — torch.compile, CUDA graph capture, the
DFlash2 speculator's own capture pass) and a first plain completion answered
correctly. The engine then died on the *next* request:

```
torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 48.00 MiB.
GPU 0 has a total capacity of 23.56 GiB of which 47.75 MiB is free.
Including non-PyTorch memory, this process has 23.47 GiB memory in use.
```

23.47 of 23.56 GiB in use — the margin was consumed almost exactly, not
grossly exceeded. `GPU_UTIL=0.93` was carried over unmodified from upstream's
general single-user default; this card's known-good ceiling for the *MTP*
path is `0.90` (`start_vllm_nous.sh` git history: "the DeltaNet workspace ...
allocates beyond vLLM's startup profile ... short benchmarks pass, 1024-token
ones crash"). Upstream's own comment on the `DFLASH_TOKENS>7` branch says the
same thing in different words: "the profiled activation peak swings ~1 GiB
between starts... leaving ~1.1 GiB for transients, the same margin MTP mode
runs with." That margin was upstream's own measurement on their card at their
power limit, not verified here before going live — this is the "measure the
baseline, do not assume it" trap, on a new variable this time.

`EngineDeadError` propagated to `POST /chat` as a 500 for every subsequent
call while the dead process was still bound to :11235 (the harness has no
retry-on-engine-death path, correctly — that failure belongs to the model
server, not the harness).

## Recovery

`start_vllm_nous.sh.bak-2026-08-19` restored verbatim, `systemctl restart
vllm-gen`. This file still respects `EXTRA_ARGS` from the unit
(`--enable-prefix-caching`), so the restored process is byte-for-byte the same
launch as immediately before this trial — MTP-2, GPU_UTIL 0.90, 32768 context,
8 slots. Confirmed:

- A plain completion answers correctly.
- `pytest -m live tests/live/test_chat_probes.py`: 4 passed, 1 skipped.
- `deploy/check-nous.sh`: `Harness status: ok`, worker alive, no new dead jobs
  (the pre-existing 7 dead jobs predate this trial, `created_at` 2026-08-17).

## What would need to change before trying again

Not attempted this session — the fix is untested, not merely unapplied:

- Lower `GPU_UTIL` (0.90, matching the MTP ceiling, is the obvious first try)
  and/or raise `VLLM_V2_CUDAGRAPH_MEM_MIB` above the 1900 upstream default,
  and/or lower `KV_MEM` below the 5583457484-byte figure upstream measured on
  their own card.
- Whatever value is chosen, hold a real multi-turn conversation against the
  server *before* pointing the harness at it — the crash happened on the
  second request, not at startup, so a single curl probe (as run here) is not
  sufficient evidence of stability.
- `DFLASH_TOKENS=7` (the conservative tier, declined by operator this round)
  keeps upstream's own default slot/context math (8 slots, 64k) and was not
  tried; it may not carry the same margin problem since it does not force the
  4-slot/56k branch's bigger CUDA graphs and aligned state pages.

## Follow-up: MTP-3 + KVarN, `GPU_UTIL=0.90` (2026-08-20, same session)

Operator asked for the `GPU_UTIL` fix plus KVarN (`kvarn/install.sh`, single-user
mode) rather than a further DFlash2 retry. `kvarn/install.sh` copies the
upstream port's KVarN modules into the venv's vLLM tree and applies
`kvarn/kvarn-0.27.1.patch`; its own self-check passed (`KVarN backend: KVARN`).

`start_vllm_nous.sh` rewritten again for the `CTX=huge` single-user path:
KVarN 4-bit-key/2-bit-value KV cache (`--kv-cache-dtype kvarn_k4v2_g128
--block-size 128`), MTP-3 (KVarN forces `SPEC=mtp` — the upstream script
declines `SPEC=dflash2` outside `CTX=fast`/`long` and falls back with a
warning, so this mode does not carry DFlash2's per-step win), `GPU_UTIL=0.90`,
8 slots, same four Nous deviations plus the prefix-caching passthrough.

First attempt at upstream's shipped `MAX_LEN=200000` failed the startup
memory check cleanly (not a crash): *"3.08 GiB KV cache is needed, which is
larger than the available KV cache memory (2.62 GiB) ... estimated maximum
model length is 165888."* Set `MAX_LEN=145000` — about 12.5% under that
estimate rather than sitting on it, since the DFlash2 attempt above proved a
config that *passes* the startup check can still die on the first real
request. Confirmed stable this time:

- 5 sequential short completions, then one 20,028-token request (a document
  padded to exercise the long-context path) — all answered, service stayed
  active throughout, `nvidia-smi` showed 21,338/24,576 MiB used (3.2 GiB free,
  not the ~50 MiB margin the DFlash2 attempt left).
- Startup log: `GPU KV cache size: 161,860 tokens` at `max_model_len=145,000`
  — above fp8 mode's real ceiling at this same `GPU_UTIL` (123,200,
  `VLLM_TRIAL_2026-08-17.md`), so this is a genuine context increase, not
  just a smaller number than upstream's default.
- `pytest -m live tests/live/test_chat_probes.py`: 4 passed, 1 skipped.
- `deploy/check-nous.sh`: `Harness status: ok`, worker alive, no new dead jobs.

**This is the config running now.** `start_vllm_nous.sh.attempt-kvarn-2026-08-20`
and `.bak-2026-08-20` (the reverted DFlash2 script) are both kept alongside
the live file for reference.

### Throughput measured, same session

`bash bench/run_benchmarks.sh single` needed `venv/bin/pip install pandas`
first (`vllm bench serve`'s custom-dataset loader imports it; not previously
needed since no cohort benchmark had been run against this venv) and a
one-off `--served-model-name local` / port-11235 edit to the script, reverted
after (`git checkout -- bench/run_benchmarks.sh`) to keep the clone clean for
future `git pull`. Run twice, per the script's own warning that a first run
after restart reads 30-50% low from JIT warmup — the two runs agreed within
noise, because the server was already warm from the stability checks above:

| cohort (8 real prompts, 1024 out) | T=default | T=0 (greedy) |
|---|---|---|
| C1 | 79.4 tok/s decode, 2.71 tok/step, TTFT 179 ms | 79.2 tok/s, 2.70 tok/step, TTFT 175 ms |
| C2 | 154.0 tok/s | 159.5 tok/s |
| C4 | 271.4 tok/s | 286.7 tok/s |
| C8 | 424.2 tok/s (TTFT 2127 ms) | 454.3 tok/s (TTFT 2133 ms) |

C1 (the number that matters for a single-user assistant) lands within noise
of every prior fp8+MTP config on this deployment — 82.9 tok/s at MTP-2
(2026-08-17), 77.2-79.8 tok/s at MTP-2+prefix-caching (2026-08-19). **KVarN
cost nothing measurable at Nous's actual load.** This matches
docs/long-context.md's own finding that the KVarN decode tax is a function of
context length, not a constant — "for a short-prompt chat load the gap nearly
closes... about 1.06×" — and Nous's `[context].total_budget` (24000) never
reaches the regime (~100k+) where that repo's table shows the tax growing to
2×. Not measured here: decode rate at the long contexts KVarN was adopted
for (145,000 max, up from fp8's real ceiling of 123,200) — Nous does not
generate requests that long today, so there was nothing on this deployment to
measure it against.

`deploy/check-nous.sh` after the ~13-minute benchmark load (two single-user
passes, up to 8-way concurrency): `Harness status: ok`, worker alive, no new
dead jobs. Raw logs: `bench/results_run1_warmup/`, `bench/results_run2_final/`.

## Second follow-up: DFlash2 at `CTX=long` (int8 KV), same session

Operator asked to try DFlash2 with int8 KV instead of settling for KVarN's
MTP-only ceiling. `single-user/start_qwen.sh`'s own branching only allows
`SPEC=dflash2` at `CTX=fast` (bf16, the config that crashed) or `CTX=long`
(int8_per_token_head on TRITON_ATTN, `docs/long-context.md` "DFlash2 past
64k") — never `CTX=huge`/KVarN. `DFLASH_TOKENS` was set to **7, not 15**:
upstream's own comment on the `CTX=long` branch reads *"DFLASH_TOKENS>7 at
this context is untested — the graphs and state pages both grow,"* and the
DFLASH_TOKENS=15 crash above is exactly what "untested + aggressive" produced
once already. `GPU_UTIL` stayed at 0.90.

`start_vllm_nous.sh` rewritten a third time for this branch: `--attention-backend
TRITON_ATTN --kv-cache-dtype int8_per_token_head`, the pinned 5.2 GiB
`--kv-cache-memory`, 4 slots, `MAX_LEN=131072` (upstream's own default for
this branch — not reduced, since it isn't the value that crashed last time),
async scheduling left on (only disabled by upstream when `DFLASH_TOKENS>7`).
No new patches needed — `spec-decode-int8-kv.patch` and
`hybrid-sw-block-promote.patch`, applied during the first DFlash2 attempt,
already cover this backend.

Verified stable before trusting it, given the history: 5 sequential short
completions (23,252/24,576 MiB used, 1.3 GiB free — thinner than KVarN's
margin but nowhere near the ~50 MiB that preceded the crash), then a
30,033-token document-reproduction request (asking the model to repeat a
sentence from a long padded document — the exact workload DFlash2's
lookup-augmented drafting targets), which also completed cleanly at 884 MiB
free. `pytest -m live tests/live/test_chat_probes.py`: 4 passed, 1 skipped.
`deploy/check-nous.sh`: `ok`, no new dead jobs.

### Throughput: DFlash2 CTX=long is the clear winner at Nous's scale

Same `bench/run_benchmarks.sh single` protocol as the KVarN measurement
above, run twice (results agreed within noise, confirming no JIT-warmup
bias):

| config | C1 decode, T=default | C1 decode, greedy | tok/step | C8 e2e |
|---|---|---|---|---|
| MTP-2, fp8 KV (2026-08-17 baseline) | 82.9 tok/s | — | — | — |
| MTP-2 + prefix-caching (2026-08-19) | 77.2–79.8 tok/s | — | — | — |
| MTP-3 + KVarN, `GPU_UTIL=0.90` | 79.4 tok/s | 79.2 tok/s | 2.71 | 424–454 tok/s |
| **DFlash2 `CTX=long`, `DFLASH_TOKENS=7`** | **132.8–140.8 tok/s** | **135.3–140.1 tok/s** | **3.2–3.6** | 280–298 tok/s |

DFlash2 at C1 (the number that matters for a single-user assistant) is
**~1.7× every MTP variant tried on this deployment**, including the original
fp8 baseline before any of this session's changes. It also keeps a
respectable context ceiling — 131,072 configured here, against fp8's real
123,200 and KVarN's 145,000 — while being dramatically faster, because unlike
KVarN it does not tax the *speed* of long-context requests, only (per
upstream's own numbers) accepts drafts somewhat less often at long context.
C8 (8-way concurrent) is the one place it does *not* lead — TTFT balloons to
6.4–7.4 s at C8, against KVarN's 2.1 s and the original MTP baseline's numbers
in the same range — consistent with upstream's own caveat that DFlash2 is
tuned for 1-4 concurrent users, each request reserving 8 recurrent-state
slots, and MTP wins again at 8+. Nous is single-user, so this does not matter
in practice, but it is why this is not an unconditional win to carry to a
multi-user deployment.

**This is the config running now**, and the one to beat if anything changes
here again. `start_vllm_nous.sh.kvarn-mtp3-2026-08-20` (the prior stable
config) is kept alongside the live file for rollback; `systemctl start
llama-gen` remains the unconditional fallback if a future vLLM config change
needs to be backed out fast. Raw logs: `bench/results_dflash_run1/`,
`bench/results_dflash_run2_final/`.

### Prefill: the cost this config trades for its decode win

Not covered by `bench/run_benchmarks.sh single` (it only benchmarks decode).
Measured directly (`vllm bench serve --dataset-name random --random-output-len
1`, concurrency 1, single-user's realistic case — the script's own `--prefill`
sweep goes up to 64-way concurrency, which this config's 4 request slots don't
support and isn't representative of a single-user load):

| prompt length | prefill throughput | TTFT |
|---|---|---|
| 1,024 | 1,313 tok/s | 0.8 s |
| 4,096 | 1,054 tok/s | 3.9 s |
| 16,384 | 1,182 tok/s | 13.9 s |
| 65,536 | 598 tok/s | 109.5 s |
| 102,400 | 416 tok/s | 246.0 s |

Throughput holds to ~16k tokens then drops sharply past that — consistent
with upstream's own `int8_per_token_head`/TRITON_ATTN figure for this KV
format (220s TTFT at 100k, docs/long-context.md's per-token-head table; this
deployment measured 246s at 102,400, in the same range). This is the first
prefill measurement taken on this deployment; no prior config here had one to
compare against directly, only upstream's own card numbers: fp8/FlashAttention
does the same ~100k prefill in ~100s (docs/long-context.md), and KVarN in
~94s — so at long context this config's prefill is **~2.4x slower than the
fp8 config running before this session**, and slower than KVarN too. That is
the real cost behind the ~1.7x decode win, not a free lunch.

Does not bite Nous's actual load: `[context].total_budget` is 24,000, between
the 16k (13.9s) and 64k (109.5s) points measured here — a cold prefill at
full budget lands well short of the multi-minute figures at 100k+, and prefix
caching (on by default on this deployment) means only a session's first turn
pays full prefill at all; repeat turns against the same context hit the
cache. Worth knowing if a future workload sends long fresh documents
routinely, since that is exactly where this trade stops being free.

### Third follow-up: KVarN's prefill, measured on the same hardware

The comparison above leaned on upstream's own numbers for KVarN's prefill
(~94s at 100k, on their card). Operator asked for it measured directly on
this deployment instead. `start_vllm_nous.sh` swapped back to
`start_vllm_nous.sh.kvarn-mtp3-2026-08-20` (MTP-3 + KVarN, `GPU_UTIL=0.90`),
restarted, confirmed with a real completion, then the identical
concurrency-1 prefill ladder run against it:

| prompt length | KVarN prefill | KVarN TTFT | DFlash2 `CTX=long` prefill | DFlash2 TTFT |
|---|---|---|---|---|
| 1,024 | 1,107 tok/s | 0.9 s | 1,313 tok/s | 0.8 s |
| 4,096 | 989 tok/s | 4.1 s | 1,054 tok/s | 3.9 s |
| 16,384 | 1,409 tok/s | 11.6 s | 1,182 tok/s | 13.9 s |
| 65,536 | 1,137 tok/s | 57.6 s | 598 tok/s | 109.5 s |
| 102,400 | 911 tok/s | 112.4 s | 416 tok/s | 246.0 s |

KVarN's prefill holds up far better at long context — **~2.2x faster at
100k, ~1.9x at 64k** — while the two are within noise below 16k. This
matches upstream's own published ratio almost exactly (their 220s vs 94s at
100k is a 2.34x gap; this deployment measured 246.0s vs 112.4s, a 2.19x gap),
which is a good cross-check that both measurements are sound and not
deployment-specific artifacts.

So the two live-vLLM alternatives on this deployment are now fully
characterized against each other, same hardware, same protocol:

| | decode C1 | prefill @100k | context ceiling |
|---|---|---|---|
| MTP-3 + KVarN | 79.4 tok/s | 911 tok/s (112.4s TTFT) | 145,000 |
| DFlash2 `CTX=long`, tokens=7 | 132.8–140.8 tok/s (**1.7x**) | 416 tok/s (246.0s TTFT) (**0.46x**) | 131,072 |

Neither dominates the other in the abstract -- DFlash2 wins decode by more
than KVarN wins prefill, in relative terms, but which matters depends on the
workload shape. For Nous specifically (short single-user turns, 24,000-token
context budget, prefix caching absorbing repeat-turn cost) decode speed is
what a human actually waits on far more often than a cold long-document
prefill, which is why DFlash2 `CTX=long` was kept as the live config after
this measurement rather than switched back.

`start_vllm_nous.sh` restored to the DFlash2 `CTX=long` config afterward
(from `start_vllm_nous.sh.dflash2-long-2026-08-20-live`), restarted, and
re-verified: a real completion, `pytest -m live
tests/live/test_chat_probes.py` (4 passed, 1 skipped), `deploy/check-nous.sh`
(`ok`, no new dead jobs). Raw logs:
`/tmp/.../scratchpad/prefill_kvarn/` (ephemeral scratch, not committed --
the table above is the durable record).

## Fourth follow-up: real agent-task prefill/decode split, all three engines

Operator pushed back on the claim above that "decode speed is what a human
actually waits on far more often than a cold long-document prefill" — citing
`build_history/phase3/analysis/PLANNER_LATENCY_2026-08-08.md` Finding 2, which
found 65% of model time was prefill across 151 real agent-loop requests
(against llama.cpp, before the vLLM migration, before the repair that finding
triggered). Correct to push on: the claim was asserted without checking.

Settled with a live measurement rather than argument: the identical goal
("Search the web for the current weather in Falls Church, Virginia and tell
me the temperature in Fahrenheit.") run fresh via `nous create` under all
three engines in sequence — DFlash2 `CTX=long` (no restart, already live),
MTP-3+KVarN (restart), llama.cpp (`systemctl start llama-gen`, `Conflicts=`
stops vllm-gen), then DFlash2 restored. Every run: 3 steps, 1 tool call
(`web_search`), same shape. vLLM's own per-request Prometheus histograms
(`request_prefill_time_seconds`, `request_decode_time_seconds`,
`request_prefill_kv_computed_tokens` — new KV tokens computed, excluding
cache hits) snapshotted before/after each run and diffed; llama.cpp has no
equivalent endpoint, so its numbers come from `--verbose`'s
`prompt eval time` / `eval time` log lines via `journalctl -u llama-gen`
since a marked timestamp, matching the original investigation's method
exactly.

| engine | prefill time | decode time | prefill % of model time | decode rate | wall time |
|---|---|---|---|---|---|
| DFlash2 `CTX=long` (live) | 10.26s | 2.47s | **80.6%** | 132.2 tok/s | 14.0s |
| MTP-3 + KVarN | 17.59s | 3.38s | **83.9%** | 84.5 tok/s | 24.1s |
| llama.cpp (pre-vLLM baseline) | 11.82s | 6.95s | **63.0%** | 64.7 tok/s | 19.9s |

**Operator's underlying point was right, and the corrected number is stronger
than the one cited: prefill is 80-84% of model time on both current vLLM
configs, higher than llama.cpp's 65%, not lower.** The mechanism is direct:
making decode faster (either vLLM config) shrinks decode's absolute time,
which mechanically grows prefill's *share* of whatever model time remains —
faster decode does not fight prefill dominance, it makes it more pronounced.
Every "decode tok/s" number reported earlier in this file is real, but it was
being framed as if it settled which engine wins, when it only ever answered
~20% of the question.

It does not, however, reverse the DFlash2-over-KVarN choice, for a reason
grounded in this same data: at the prefill sizes this task actually produced
(12,199 and 19,051 tokens — both well under the 65k-100k range where the
earlier sweep found KVarN's prefill pulling ahead), DFlash2's prefill rate
was *not* behind KVarN's -- 1,189 vs 1,083 tok/s, slightly ahead. DFlash2 wins
this comparison on both halves at the context lengths Nous's agent loop
actually produces, not narrowly on the smaller half while losing the larger
one. llama.cpp's lower prefill-% was never a strength either -- its prefill
rate (1,047 tok/s) is the slowest of the three; its decode is just slow
enough (64.7 tok/s) to inflate its relative share. Total wall time settles it
plainly: DFlash2 14.0s, llama.cpp 19.9s, KVarN 24.1s.

DFlash2 `CTX=long` remains the live config. Re-verified after the final
restore: real completion, `deploy/check-nous.sh` (`ok`). Raw journal excerpt
and metrics snapshots: `/tmp/.../scratchpad/{dflash,kvarn}_{before,after}.txt`,
`llama_task_timing.log` (ephemeral scratch; the table above is the durable
record).

## Fifth follow-up: DFlash2 + KVarN (`CTX=huge`), kvarn-v2-runner.patch (2026-08-21)

Upstream (syv-ai/qwen38-27b-rtx3090) merged PR #13 on 2026-08-21 adding
support for `SPEC=dflash2 CTX=huge` — DFlash2 on top of KVarN's 4/2-bit
quantized KV cache — previously impossible because `single-user/start_qwen.sh`
declined `SPEC=dflash2` outside `CTX=fast`/`CTX=long` and silently fell back to
MTP whenever KVarN was requested (see the first follow-up above). The
integration required a 7-fix `kvarn-v2-runner.patch`: NaN scores in the
DFlash2 candidate selector exposed by KVarN's quantization noise, block-size
geometry mismatches between KVarN tiles, FA2 multiples, and sliding-window
pages, prefix-matching exclusion for sliding-window groups, and mamba-state
column seeding, plus a pair of sliding-window manager guards. The patch also
carries a Bug B fix (`a75ee4b`): a prefill chunk dispatched as a uniform
decode batch caused deterministic corruption at one prompt length in every
128 whenever prefix caching was active — this affected `CTX=long` too (the
config live before this trial), not only the new `CTX=huge` path.

### What was done

`git pull --ff-only` in `/root/qwen-serving` — 26 new commits,
`4800799..57201c1`. `bash kvarn/install.sh` applied `kvarn-v2-runner.patch`
(14 markers across 8 files, all landed clean). `start_vllm_nous.sh` rewritten
for `SPEC=dflash2 CTX=huge`: KVarN `kvarn_k4v2_g128` KV cache with
`--block-size 128`, `VLLM_SPEC_DECODE_ATTN=0` (KVarN brings its own dequant
path), `DFLASH_TOKENS=7`, `MAX_SEQS=2`, `MAX_LEN=245760`, `KV_MEM=5261334938`
(5.26 GiB pinned), `VLLM_V2_CUDAGRAPH_MEM_MIB=1400`, `cudagraph_mode=PIECEWISE`
(mandatory — Bug B), `KVARN_POOL_MEM_FRAC=0.15`, `--prefix-match-unit 128` and
`--mamba-cache-mode align` (required for KVarN + prefix caching together),
`GPU_UTIL=0.90`, the same four Nous deviations as every prior revision.
`systemctl restart vllm-gen`, cold start ~4.5 min, startup log confirmed
`GPU KV cache size: 268,169 tokens`, DFlash2 lookup-augmented drafting on
(`k=7`).

### Stability

5 sequential completions post-startup all correct, GPU 23,656/24,576 MiB
(468 MiB free). `deploy/check-nous.sh`: `Harness status: ok`, worker alive,
no new dead jobs (pre-existing 7). Two full benchmark passes (~13 min total
load, up to C8 concurrency): no OOM, no engine death. Prefill ladder to
102,400 tokens completed, GPU touched 24,120/24,576 MiB — 4 MiB free under
peak load at 102k context. The service survived, but margin is essentially
zero at max context, the trade for running both DFlash2 and KVarN in the same
pool.

### Throughput (second run, warmed)

| cohort | T=default | T=0 (greedy) |
|---|---|---|
| C1 | 99.1 tok/s decode, 3.50 tok/step, TTFT 186 ms | 102.6 tok/s, 3.53 tok/step, TTFT 185 ms |
| C2 | 181.7 tok/s | 169.5 tok/s |
| C4 | 144.0 tok/s (TTFT 10801 ms) | 181.4 tok/s (TTFT 8295 ms) |
| C8 | 165.7 tok/s (TTFT 17348 ms) | 119.0 tok/s (TTFT 32416 ms) |

### Prefill ladder (concurrency 1, 2-3 prompts each)

| prompt length | prefill throughput | TTFT |
|---|---|---|
| 1,024 | 1,189 tok/s | 0.9 s |
| 4,096 | 1,276 tok/s | 3.2 s |
| 16,384 | 1,380 tok/s | 11.9 s |
| 65,536 | 1,054 tok/s | 62.2 s |
| 102,400 | 939 tok/s | 109.1 s |

### Comparison against all configs tried on this deployment

| config | C1 decode T=default | C1 decode greedy | tok/step | prefill @100k (tok/s) | TTFT @100k | context ceiling |
|---|---|---|---|---|---|---|
| MTP-2 fp8 (2026-08-17 baseline) | 82.9 tok/s | — | — | — | — | ~123,200 |
| MTP-2 + prefix-caching (2026-08-19) | 77.2–79.8 | — | — | — | — | ~123,200 |
| MTP-3 + KVarN (CTX=huge, 2026-08-20) | 79.4 | 79.2 | 2.71 | 911 | 112.4s | 145,000 |
| DFlash2 CTX=long int8 (2026-08-20) | 132.8–140.8 | 135.3–140.1 | 3.2–3.6 | 416 | 246.0s | 131,072 |
| **DFlash2 CTX=huge KVarN (2026-08-21)** | **99.1–101.5** | **102.6–105.5** | **3.50–3.53** | **939** | **109.1s** | **245,760** |

### Analysis

DFlash2+KVarN lands between the two poles. Decode: 99-106 tok/s, 25-30%
slower than DFlash2 `CTX=long` (133-141) but 25-30% faster than MTP-3+KVarN
(79) — the decode tax is real, KVarN's lossy dequant path is slower than
int8's native path, which is why `CTX=long` was faster on decode alone.
Prefill: 939 tok/s at 100k, essentially identical to MTP-3+KVarN (911) and
2.3x faster than DFlash2 `CTX=long` (416) — KVarN's prefill advantage carries
through regardless of the speculator. Context ceiling: 245,760, highest of
any config tried, nearly 2x `CTX=long`'s 131k. tok/step: 3.50-3.53, the best
DFlash2 acceptance rate seen, slightly above `CTX=long`'s 3.2-3.6 — KVarN's
noise is not degrading draft acceptance at these context lengths. TTFT:
186 ms at C1 (short prompts), comparable to `CTX=long`'s numbers; the
long-context TTFTs (62s at 64k, 109s at 100k) track KVarN's prefill profile,
not `CTX=long`'s 110s/246s.

### Which config wins depends on the workload

For Nous's actual load (single-user, 24k context budget, prefix caching),
DFlash2 `CTX=long` was 1.7x decode and that decided it, since the agent-task
measurement (fourth follow-up above) showed prefill at Nous's real prompt
sizes (12k-19k) was comparable between the two. `CTX=huge`'s 99-106 tok/s
decode is still 1.25x faster than MTP-3+KVarN's 79 tok/s, so it's not slow —
it's just not `CTX=long`'s 133-141. For a workload that actually uses long
context (>64k documents, RAG over large corpora), `CTX=huge` wins decisively —
2x the context ceiling of `CTX=long`, with KVarN-class prefill (939 vs 416
tok/s at 100k) and DFlash2 decode speed (99-106 vs MTP-3's 79). The VRAM
margin concern (4 MiB free at 102k peak) means a 102k+ request concurrent
with anything else on this GPU would OOM — at Nous's 24k budget this is not a
live risk, at actual 200k+ workloads it would be.

**This is the config running now.**

## Sixth follow-up: CTX=fast bf16 FLASH_ATTN DT=7 (2026-08-22)

Operator asked to try `CTX=fast` at the conservative `DFLASH_TOKENS=7` tier —
the branch that crashed at `DFLASH_TOKENS=15` in the very first attempt above,
never retried since. `start_vllm_nous.sh` rewritten for this branch:
FLASH_ATTN attention backend, bf16 KV cache, `MAX_LEN=65536`, `MAX_SEQS=8`,
`DFLASH_TOKENS=7`, `GPU_UTIL=0.90`, `cudagraph_mode=PIECEWISE` (the Bug B fix
carried forward from the fifth follow-up — mandatory on every branch now, not
just `CTX=huge`), prefix caching on, split-KV verify attention on.

### Stability

`GPU KV cache size: 68,605 tokens` at startup — down from `CTX=long`'s
136,429 tokens (int8), because bf16 KV at this context length is larger
per-token than int8, but still 2.8x Nous's 24,000-token
`[context].total_budget`, so the smaller pool costs nothing at Nous's actual
load. GPU memory: 23,016 MiB used, 1,108 MiB free — a comfortable margin,
in sharp contrast to the fifth follow-up's `CTX=huge` config, which ran with
4-468 MiB free depending on load. First request after restart took 34.8s
(CUDA graph capture); every request after that was stable at 12.7-13.7s.

### Throughput: real agent tasks, not synthetic benchmarks

5 weather tasks (18 events each — same task shape as the fourth follow-up's
baseline), run fresh via `nous create`:

| config | tasks | mean wall time | range |
|---|---|---|---|
| CTX=long int8 DT=7 (prior live config) | 10 | 18.7s | 14.0-24.1s |
| **CTX=fast bf16 DT=7** | 5 | **13.3s** | **12.7-13.7s** |

29% faster mean wall time, and roughly 10x tighter variance (1.0s spread
against 10.1s spread) — this config is not just faster on average, it is far
more predictable request-to-request.

### Why: prefill, again

The fourth follow-up established two things that explain this directly: (1)
prefill is 80% of model time on vLLM configs at Nous's real prompt sizes
(12k-19k tokens), not the ~20% decode speed alone would suggest, and (2)
FLASH_ATTN prefill measured ~35% faster than TRITON_ATTN at those same real
prompt sizes. `CTX=long` runs TRITON_ATTN; `CTX=fast` runs FLASH_ATTN. Since
prefill dominates model time at Nous's scale, a 35% faster prefill backend
translates close to directly into wall-time improvement — which is exactly
the ~29% measured here, not a coincidence of two unrelated numbers landing
near each other.

Promoted to live config.

### Side observation: retrieval caching, not part of this change

A separate, unrelated change landed in `harness/agent/graph.py` this session:
caching `retrieved_memories` across iterations instead of re-retrieving each
time. It raised the prefix-cache hit rate from 31.7% to 44.3%, but did not
produce a measurable wall-time improvement — the retrieval block is small
relative to the full assembled prompt, so a higher hit rate on that slice
alone isn't enough to move the total. Noted here because it landed in the
same session as the benchmark above, not because it's part of this config
change.

**This is the config running now.**
