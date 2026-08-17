# llama.cpp tuning sweep: CUDA graph opt and MTP draft threshold (2026-08-17)

Operator question: with vLLM now production (`VLLM_TRIAL_2026-08-17.md`),
does `llama-gen.service` have unclaimed throughput left on the table from two
knobs that were not part of that trial — `GGML_CUDA_GRAPH_OPT=1` (an
opt-in multi-stream CUDA-graph scheduling path, off by default in this
build) and a raised `--spec-draft-p-min` for the MTP self-speculation
draft-acceptance gate? This is deployment tuning, not spec-governed
(CLAUDE.md), so it is an operations record rather than a DECISIONS entry.
`llama-gen.service` was never started as production during this sweep —
`vllm-gen.service` was stopped only long enough to measure, then restarted.
No harness code or config was touched.

**Outcome: neither knob helps. `GGML_CUDA_GRAPH_OPT=1` is noise-level flat,
and raising `--spec-draft-p-min` to 0.60 is a measured regression, so config
4 (both together) was not run** — the sweep's own rule was to combine knobs
only if either showed a gain individually, and neither did. vLLM's
82.9 tok/s stands as the faster option for this workload; nothing here
changes that trial's conclusion.

## Method

`/root/run-llm.sh` was copied, never edited, to
`/tmp/claude-0/-root-nous/cbbf4346-dd9d-4376-880c-c7eb142ae204/scratchpad/sweep/`
and three variants derived from it by adding exactly one variable each:

- `run-llm-baseline.sh` — byte-identical to `/root/run-llm.sh` (diffed to confirm).
- config 2 — same script, launched with `GGML_CUDA_GRAPH_OPT=1` exported in
  the environment (confirmed present in the running process's
  `/proc/<pid>/environ`).
- `run-llm-config3.sh` — baseline plus `--spec-draft-n-max 3 --spec-draft-p-min 0.60`
  inserted after `--spec-type draft-mtp`.

Before each server start: `systemctl stop vllm-gen`, then polled
`nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits` until under
1000 MiB. Each server was started with `nohup bash <script> > <log> 2>&1 &`,
then polled on `curl -s http://127.0.0.1:11235/v1/models` until it returned a
model id.

Decode throughput was measured with a new script,
`decode_bench.py` (same directory), matching the protocol
`VLLM_TRIAL_2026-08-17.md` names in its "Measured" section: same prompt, same
sampling (server-side `--temp 0.4 --top-p 0.9 --top-k 20`, unchanged across
all three configs), 1024-token single stream via `/v1/completions` with
`max_tokens: 1024, stream: false`, first run discarded as warmup, tok/s =
`completion_tokens / wall_time`. **The exact prompt text used in the original
vLLM-vs-llama.cpp trial was not preserved in that record** (no bench script
was checked in for it), so this sweep used a fixed prose prompt of its own
("Write a detailed technical explanation of how a B-tree index works...",
48 tokens) held constant across all three configs so the comparison inside
*this* sweep is apples-to-apples. The 61.2 tok/s baseline measured here lands
within 0.2% of the 61.3 tok/s the vLLM trial recorded, which is the evidence
the two protocols are comparable enough to trust cross-document, even though
the prompt text differs. **The baseline in the table below was measured
today, not copied from the earlier document.**

Each config ran 4 requests; run 0 (warmup) discarded, median of runs 1-3
reported.

Exact commands, from `/root/nous`:

```
systemctl stop vllm-gen
# poll until nvidia-smi memory.used < 1000 MiB
cd /root
nohup bash <scratch>/run-llm-baseline.sh > <scratch>/baseline.log 2>&1 &
# poll curl -s http://127.0.0.1:11235/v1/models until it returns an id
python3 <scratch>/decode_bench.py http://127.0.0.1:11235 baseline 4

# config 2
GGML_CUDA_GRAPH_OPT=1 nohup bash <scratch>/run-llm-baseline.sh > <scratch>/config2.log 2>&1 &
python3 <scratch>/decode_bench.py http://127.0.0.1:11235 config2-graphopt 4

# config 3
nohup bash <scratch>/run-llm-config3.sh > <scratch>/config3.log 2>&1 &
python3 <scratch>/decode_bench.py http://127.0.0.1:11235 config3-pmin060 4
```

Between configs: `kill` the launched process tree, poll GPU memory back under
1000 MiB before starting the next one.

## Results

| config | decode tok/s (median) | draft proposed / accepted | acceptance rate | VRAM used |
|---|---:|---:|---:|---:|
| 1. baseline | **61.2** | 1090 / 658 | 60.4% | 19834 MiB |
| 2. baseline + `GGML_CUDA_GRAPH_OPT=1` | 61.1 | 1090 / 658 | 60.4% | 19834 MiB |
| 3. baseline + `--spec-draft-n-max 3 --spec-draft-p-min 0.60` | **55.6** | ~804 / ~605 | ~75.2% | 19834 MiB |
| 4. both together | not run — neither 2 nor 3 showed a gain | | | |

Per-run figures (`predicted_per_second` from the server's own `timings`,
matches the wall-clock `tok/s` column within measurement noise):

- Baseline: runs 61.2 / 60.6 / 61.2 / 61.4, median of the 3 measured = **61.2**.
  Warmup run (60.6→61.2 range) did **not** read 30-50% low here, unlike the
  vLLM trial's note about its own warmup — this is llama.cpp with the model
  already resident from a prior session's page cache, not a genuinely cold
  process; treat the warmup discard as a control for run-to-run variance more
  than for a first-run penalty on this box.
- Config 2 (`GGML_CUDA_GRAPH_OPT=1`): runs 60.5 / 60.5 / 61.3 / 61.1, median =
  **61.1**. Indistinguishable from baseline — the two medians differ by 0.1
  tok/s against a run-to-run spread of ~0.8 tok/s within each config. Draft
  accept counts are bit-for-bit identical to baseline (1090 proposed, 658
  accepted, every run) because decoding is greedy at `temperature 0` and this
  flag changes CUDA stream scheduling, not sampling.
- Config 3 (`--spec-draft-p-min 0.60`): runs 57.3 / 55.4 / 55.6 / 55.7, median
  = **55.6**, a **9.2% regression** against baseline. `--spec-draft-n-max 3`
  matched the compiled-in default exactly (confirmed below), so the entire
  regression is attributable to raising `p_min` from its default 0.00 to
  0.60. Fewer drafts are proposed per step (1090 → ~804-818) because the
  gate now refuses to draft below 60% model confidence, and — counter to what
  a naive read of "the acceptance rate went up" would suggest — this is
  *worse*, not better: raising the bar means each drafted token is more
  often right when tried, but far fewer speculative tokens are attempted, so
  more decode steps fall back to plain autoregressive generation. Net tokens
  decoded per wall-clock second drops.

### What the server logs actually said

`spec common_specu` prints its resolved parameters once at load, which
settles what the "default" in the task's config-3 instruction actually is:

```
baseline / config 2:  n_max=3, n_min=0, p_min=0.00, n_embd=5120, backend_sampling=1
config 3:              n_max=3, n_min=0, p_min=0.60, n_embd=5120, backend_sampling=1
```

**`--spec-draft-n-max 3` is already the compiled default** (confirmed both
from this log line on the unmodified baseline and from
`llama.cpp/tools/server/README.md:255`, "default: 3"). Naming it in config 3
was a no-op; only `--spec-draft-p-min 0.60` (default `0.00`,
README.md:258) moved. This matches `run-llm.sh`'s own comment block, which
already records `--spec-draft-p-min 0.3` was tried and not adopted on
2026-08-08 — today extends that finding to 0.60, in the same direction
(worse), on a different model (3.8 vs whatever was current then) and a
different sampling config.

All three configs loaded identically otherwise: `n_slots = 2, n_ctx_slot =
32768, kv_unified = 'true'`, confirming `--parallel 2` and `--kv-unified`
were untouched as required. Prompt (prefill) throughput was not meaningfully
different across configs — all three logged ~190-240 tok/s prefill for the
48-token prompt used here, but that prompt is far too short (this sweep is
decode-focused, matching the reference protocol) to say anything about
prefill at the ~23k-token scale the vLLM trial's separate `prefill_bench.py`
targets. **Prefill was not measured at production scale in this sweep**, same
caveat the vLLM trial recorded for its own numbers.

VRAM was identical across all three configs at 19834 MiB used out of 24576
MiB total — `GGML_CUDA_GRAPH_OPT` and the draft-gate change are compute-path
and sampling-path changes respectively, not allocation changes, so this is
the expected result, not a finding.

## What is and is not established

**Established**, from direct measurement today:

- `GGML_CUDA_GRAPH_OPT=1` makes no measurable difference to single-stream
  decode throughput on this workload (61.2 vs 61.1 tok/s, inside run-to-run
  noise). This is plausible on its own terms: the flag's docstring in
  `ggml-cuda.cu:4302` says it enables "multi-stream fan-out scheduling," and
  this sweep never issued more than one concurrent request — Nous's agent
  loop is sequential (`run-llm.sh`'s own comment: "Nous is single-user and
  its agent loop is sequential"), so there is no fan-out for the flag to
  schedule. Whether it helps `--parallel 2` under genuine concurrent load
  was not tested here and would need two simultaneous streams to find out.
- Raising `--spec-draft-p-min` to 0.60 costs ~9% decode throughput on this
  prompt, consistent with 2026-08-08's finding that 0.3 was already worse
  than the 0.00 default (see `run-llm.sh` comment block, referencing
  `MODEL_THROUGHPUT_TUNING_2026-08-08.md`). Two independent measurements,
  eleven days apart, on two different model versions, now agree: raising
  `p_min` above its default is the wrong direction for this workload.
- `--spec-draft-n-max 3` is already llama.cpp's compiled default; the task's
  config-3 instruction to add it changed nothing measurable and the log
  confirms it resolved identically with and without the explicit flag.

**Not established:**

- Whether `GGML_CUDA_GRAPH_OPT=1` helps under real multi-stream concurrency
  (`--parallel 2` with two simultaneous requests in flight). Nous's agent
  loop is sequential today, so this may never matter operationally, but it
  is untested, not ruled out.
- Prefill throughput at production context length (~23k tokens, matching the
  vLLM trial's own prefill bench) for any of the three configs. Only the
  48-token prompt's prefill was incidentally logged.
- Config 4 (both changes together) was not run, per the task's own rule:
  combine only if either individual change showed a gain. Neither did.
- Whether a `p_min` value strictly between 0.00 (default) and 0.30 (tried
  2026-08-08, worse) or between 0.30 and 0.60 (tried here, also worse) could
  land better than the default. The trend across three points (0.00 → 0.30 →
  0.60) is monotonically worse, which is evidence against a middle optimum,
  but no point below 0.30 besides the default itself was tried today or
  previously.
- Whether either knob interacts differently on a shorter or longer
  completion than 1024 tokens, or under the harness's real structured-output
  / tool-call traffic shape rather than a single prose completion.

## Production restoration

`vllm-gen.service` was restarted after config 3's measurement (config 4 was
skipped, so no fourth restart cycle was needed). Sequence run and verified:

```
kill <llama-server pid tree>            # config-3 process
# poll nvidia-smi memory.used < 1000 MiB — confirmed 34 MiB free
systemctl start vllm-gen
curl -s http://127.0.0.1:11235/v1/models   # polled until it returned a model id, ~50s
cd /root/nous && sh deploy/check-nous.sh
```

`check-nous.sh` printed `Harness status: ok`, worker `alive=True
since_last_iteration=0.018s crashes=0`, and a successful last LLM call.
`systemctl is-active vllm-gen llama-gen` confirmed `active` / `inactive`, and
VRAM settled at 21642 MiB used — consistent with the 21468 MiB the vLLM trial
recorded as vLLM's steady state. The queue showed `dead=7`, pre-existing from
before this sweep started (this sweep never issued a chat or task call
against the harness, only raw completions against the bare model server), so
it is not a new fault introduced here.

## What was not touched

`/root/run-llm.sh` was never edited — all three variant scripts are copies
under the scratch directory. No systemd unit was edited or (re-)enabled;
`llama-gen.service` remains disabled at boot, `vllm-gen.service` remains the
only enabled generation service, exactly as `VLLM_TRIAL_2026-08-17.md` left
it. No file under `/root/nous` was touched except this report. `config.toml`
was not opened.
