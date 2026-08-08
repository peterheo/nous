# Model throughput tuning (2026-08-08)

Operator question: can the generation model produce tokens faster? Everything
below was benchmarked against the running `llama-gen` on peter-sys.

**One change kept: `--ubatch-size 1024`.** Everything else was reverted; the GPU
is back at its 350 W limit with memory clocks unlocked. The pre-change launcher
is preserved at `/root/run-llm.sh.bak-2026-08-08`.

The first pass of this investigation stopped at the speculation and clock flags
and concluded there was nothing left. That was wrong: it had not looked at the
batch geometry, which is the main *prefill* knob, and prefill is the larger half
of model time here. The record below covers both passes.

llama-server flags are deployment, not spec-governed (CLAUDE.md), so this is an
operations record rather than a DECISIONS entry.

## Baseline

RTX 3090, Qwen3.6-27B UD-Q4_K_XL with MTP self-speculation, llama.cpp b10216.

| workload | tok/s | draft acceptance |
|---|---|---|
| free prose | 52.7 | 51% |
| grammar-constrained JSON echoing prompt strings | 71.5 | 88% |

Prefill ~1190 tok/s. Cumulative MTP statistics from the live journal: mean
accepted length 3.30, per-position acceptance 0.882 / 0.765 / 0.651.

**The roofline explains the prose figure.** The model buffer is 16.1 GiB and
the card runs ~912 GB/s at its observed 9501 MHz memory clock, so decoding one
token costs one full weight read: ~54 tok/s. Prose measures 52.7. Decode is
memory-bandwidth-bound and no flag moves that — only fewer bytes per token
does, which means a smaller quant or a smaller model, both quality decisions.

## Speculation — the default is already the optimum

`--spec-draft-n-max` defaults to 3. Both directions were tested:

| n-max | prose | json |
|---:|---:|---:|
| 2 | **56.0** | 65.6 |
| **3 (shipped)** | 52.7 | 71.5 |
| 4 | 47.6 | **73.2** |
| 5 | 42.2 | 70.1 |

The two workloads want opposite things: low-acceptance prose wants fewer drafts,
high-acceptance JSON wants more. Nous generates both — roughly 43% of tokens in
the two sampled live tasks came from `finish`, which is prose inside a JSON
string, and the rest from schema-bound decisions. 3 is the best compromise and
neither neighbour is a net win. Drafting is not free: the MTP head runs
sequentially per position over a ~248k vocabulary, so a rejected draft costs
real time, which is why n-max 5 loses 20% on prose.

## N-gram speculation — actively harmful here

`--spec-type` takes a list, so n-gram drafting can stack with MTP. The agent's
output echoes prompt strings verbatim — tool ids, URLs, evidence paths — which
looked like an ideal n-gram case. It is not:

| config | prose | json |
|---|---:|---:|
| draft-mtp + ngram-mod | 52.6 | 71.4 |
| draft-mtp + ngram-simple | 52.7 | **44.4** |
| ngram-simple alone | 40.0 | 33.2 |

`ngram-mod` changes nothing — MTP drafts first, so the n-gram path never fires.
`ngram-simple` poisons the JSON path outright, dropping acceptance from 88% to
22% and throughput by 38%. N-gram drafting alone is far worse than MTP at both.

## GPU: power limit is the only real gain, and overclocking is not viable

**Power limit 350 → 400 W: +3%, reproducible.** Prefill 1190 → 1237 tok/s,
decode 54.4 → 56.1. SM clock 1680 → 1785 MHz; the memory clock did not move,
which is why decode barely benefits. The card sits at 42 °C under sustained
load against a 95 °C slowdown threshold, so there is no thermal risk — it costs
+50 W for +3%. Reverted to 350 W pending an operator decision; `nvidia-smi -pl
400` is the whole change, plus `-pm 1` or it resets when the driver unloads.

**Locking memory to its maximum in-spec clock does nothing.** `nvidia-smi -lmc
9751` (up from 9501) measured 53.6 / 71.3 against 53.4 / 71.4 unlocked — inside
noise across two runs each.

**Overclocking proper is not practical on this box**, for three independent
reasons:

1. It is headless with no Xorg. The only supported consumer-GeForce OC path on
   Linux is `nvidia-settings` with `Coolbits`, which needs an X server; standing
   one up on the production host to chase a few percent is a poor trade.
2. `Memory Current Temp` reads `N/A` on this card, so GDDR6X junction
   temperature cannot be observed. A 3090's memory hotspot runs far above the
   core reading — 42 °C core says nothing about it — and overclocking memory
   blind is how these cards degrade.
3. The measurements say the headroom is not there anyway. Locking memory to its
   ceiling gained nothing, and +105 MHz of core clock from the power-limit test
   bought 3%. An overclock would be a low single-digit gain at best.

## Batch geometry — the one thing that worked

`--ubatch-size` (physical batch) defaults to 512 and was never set. It governs
prefill, which is ~49% of model time on this workload because the agent re-reads
a large context every iteration.

| ubatch | prefill | CUDA0 compute buffer | free VRAM |
|---:|---:|---:|---:|
| 512 (default) | 1228 tok/s | — | 3541 MiB |
| **1024 (kept)** | **1254 tok/s** | 352 MiB | 3307 MiB |
| 2048 | 1260 tok/s | 616 MiB | 2739 MiB |

Decode is untouched — 52.9 vs 53.2 tok/s, inside noise — which is expected,
since batch geometry is a prefill property. 1024 takes nearly all the gain for a
third of 2048's VRAM cost, and this GPU is shared with unsloth studio, so the
800 MiB 2048 wanted is not free.

`--backend-sampling` (default disabled, so sampling runs on CPU against a ~248k
vocabulary) measured 1227 / 53.1 / 71.4 against a 1228 / 53.2 / 71.7 baseline:
no effect, not adopted.

`--spec-draft-p-min 0.3` was tried to see whether skipping low-confidence drafts
could let a higher n-max serve JSON without the prose penalty. It cannot: with
n-max 4 it gave prose 51.0 / json 72.2, still worse on prose than the default,
and at n-max 3 it lost on both.

## What this means for task latency

Decode is 25% of model time on this workload (13.7s of 45.6s across two live
tasks) against 49% for prefill, so even a 20% throughput win would return ~5% of
task time. The speculation and clock levers are exhausted; the remaining
throughput lever is model size or quantization, which trades answer quality.
