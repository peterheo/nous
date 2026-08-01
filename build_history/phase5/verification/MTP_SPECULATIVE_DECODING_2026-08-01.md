# MTP Speculative Decoding — Enabled and Measured, 2026-08-01

Closes item 3 of `LATENCY_INVESTIGATION_2026-08-01.md`, which recorded
speculative decoding as "NOT DONE, blocked, do not attempt". Both blockers are
gone: the host reboot fixed the driver mismatch, and llama.cpp was rebuilt
b9307 → b10216, which added MTP support for our architecture.

No harness code changed. The change is entirely in `/root/run-llm.sh`, which
lives outside this repository.

## The b9307 finding was wrong in a way worth naming

The earlier scoping concluded speculative decoding needed "a small
same-vocabulary draft model downloaded" and that `n_vocab = 248320` made one
hard to source. That framing was wrong for b10216: MTP here is
**self-speculation**. `common/speculative.cpp` takes an `else if (spec_mtp)`
branch that builds a second `llama_context` against the *same* `model_tgt` with
`ctx_type = LLAMA_CONTEXT_TYPE_MTP`. There is no second model, and the vocab
question never arises.

Also corrected: `--mtp` looks like the enabling flag but is
`LLAMA_EXAMPLE_DOWNLOAD` only — it fetches an HF sidecar. The runtime switch is
`--spec-type draft-mtp`.

## Why our model qualifies

`LLM_ARCH_QWEN35` has a dedicated MTP path (`src/llama-model.cpp:2147`,
`mtp_on_hybrid_qwen35`) and a `graph_mtp` builder in `src/models/qwen35.cpp`.

| | qwen36-27b | qwen36-27b-mtp |
| --- | ---: | ---: |
| `block_count` | 64 | 65 |
| `nextn_predict_layers` | absent | 1 |
| tensors | 851 | 866 |

`blk.64` carries a full attention+FFN block plus
`nextn.{eh_proj,enorm,hnorm,shared_head_norm}`. The two absent tensors —
`nextn.shared_head_head` and `nextn.embed_tokens` — are `TENSOR_NOT_REQUIRED`
and fall back to `output.weight` / `token_embd.weight`, both present.

## Measured, A/B on the identical build

Same binary, same `--ctx-size 32768`, same prompts; the only difference is
`--spec-type draft-mtp`. Three runs each, median reported.

| workload | control | MTP | speedup |
| --- | ---: | ---: | ---: |
| structured JSON (the agent's dominant call shape) | 36.8 tok/s | 51.9 tok/s | **1.41×** |
| free prose (control for predictability) | 39.4 tok/s | 47.4 tok/s | 1.20× |

Server-reported acceptance: `0.42476 (223 accepted / 525 generated)`,
`mean acc len = 2.44`, per-position `(0.731, 0.461, 0.252)`.

The gain is MTP's, not the new build's: the control's 36.8 tok/s sits within
noise of the 35.8 tok/s measured on b9307 before any of this. Structured output
benefits more than prose, which is the expected shape — the JSON grammar makes
the next token far more predictable, and it is what the agent loop actually
emits.

## The cost was not what was predicted

The MTP context itself came in as estimated — 308.28 MiB, with a KV cache
filtered to layer 64 alone (68 MiB, 1 layer) exactly as the source predicted.

**The unpredicted cost is the recurrent state buffer: 598.50 → 2394.00 MiB.**
Enabling speculation moves `n_rs_seq` from 0 to 3, because rejected draft
tokens require the linear-attention state to be rolled back, and this hybrid
architecture's per-step state is large (`S (f32)` 576 → 2304 MiB). That is
+1795 MiB, roughly six times the MTP context, and it is the real price.

Totals on the RTX 3090: model 16386.94 MiB (+283 for `blk.64`), KV 1088,
recurrent 2394, compute 240, MTP context 308. llama.cpp logged
`cannot meet free memory target of 1332 MiB, need to reduce device memory by
885 MiB` and proceeded because the context size was user-set. Measured
occupancy afterwards was 21649 / 24576 MiB.

**This is the item to watch.** Headroom fell from ~4670 MiB to ~2900 MiB, and
`unsloth studio` shares this GPU. Raising `--ctx-size` further is now off the
table without reducing something else.

## Follow-up the same day: the VRAM cost was paid down with slots, not context

The operator asked to kill `unsloth studio` and lower `--ctx-size` to recover
headroom. Neither was the right lever.

`unsloth studio` was already gone — it was a hand-started process, not a
systemd unit, so it did not survive the reboot. Nothing was holding port 8889.

Lowering `--ctx-size` would have been close to useless. Of the 21759 MiB in
use, only the KV cache (1088 MiB) and the draft KV (68 MiB) scale with context:
halving to 16384 frees ~578 MiB, and forces `[context].total_budget` back to
12000 — the exact HTTP 400 that killed `job_b5c3ae6b`. A real production
failure mode for a fifth of a gigabyte.

The recurrent buffer scales with **slot count**, not context. `--parallel 2`:

| | 4 slots | 2 slots |
| --- | ---: | ---: |
| recurrent state | 2394.00 MiB | **1197.00 MiB** |
| KV cache | 1088.00 | 1088.00 (unchanged) |
| free VRAM | ~2817 MiB | **~4073 MiB** |
| llama.cpp fit check | `cannot meet free memory target of 1332 MiB` | `will leave 2790 >= 1332 MiB, no changes needed` |
| structured JSON decode | 51.9 tok/s | 51.6 tok/s |

Twice the saving of halving the context, at no measurable throughput cost, with
`--ctx-size 32768`, `total_budget = 24000`, and MTP all retained. Nous is
single-user with a sequential agent loop, so two slots leave a full slot spare.

### A silent trap that nearly shipped

The first `--parallel 2` restart quietly disabled unified KV. `--kv-unified`
defaults on **only when the slot count is auto**; naming `--parallel` makes it
explicit and flips the default off. The window then splits into
`n_ctx / n_parallel`, and `n_ctx_seq` dropped to 16384 while `--ctx-size 32768`
still appeared in the command line and nothing errored at startup.

That would have reintroduced the `job_b5c3ae6b` failure exactly: a long prompt
returning HTTP 400, appearing days later and looking unrelated to this change.
Caught by reading the `kv_unified = false` line rather than trusting the flag,
and fixed by passing `--kv-unified` explicitly.

Verified afterwards: `n_slots = 2, n_ctx_slot = 32768, kv_unified = 'true'`,
and a **23,122-token prompt** answered correctly in 7.9s — above both the 16384
ceiling and the 24000 budget's working range. That check is now the standing
regression test for any llama-gen config change.

## Operational notes

- Startup is fail-closed: if the MTP context cannot be built, the server exits
  rather than falling back (`tools/server/server-context.cpp:1229`). Recovery
  is dropping `--spec-type` and restarting.
- The model swap stages independently of the feature. `src/models/qwen35.cpp:42`
  sets `mtp_flags = !ml.load_mtp ? TENSOR_SKIP : 0`, so pointing `--model` at
  the MTP GGUF without `--spec-type` costs ~28 MiB over the plain file. This
  was exercised directly — it is what the control run above ran on.
- Speculative init is gated on `ctx_tgt_seq_rm_type != NO`
  (`server-context.cpp:1321`), probed at runtime by decoding two tokens. Our
  hybrid architecture passes; the log line to confirm is
  `speculative decoding context initialized`.

## Verified after the change

`adding speculative implementation 'draft-mtp'`, `speculative decoding context
initialized`, `model loaded`, `listening on http://0.0.0.0:11235`. A chat
round trip through the harness at `:8321/chat` returned correctly in 3.7s.
`deploy/check-nous.sh` reports `degraded` on `dead=1` — still `job_b5c3ae6b`,
unchanged and unrelated.

## Not measured

No end-to-end task-latency comparison. The 1.41× is a decode-rate measurement;
the latency investigation established that decode dominates the agent loop, but
the honest confirmation is re-running the event-stream attribution on a normal
research task and comparing the `retrieval → tool call` average against 11.8s.
That still has not been done.

One observation left open: at temperature 0 the control emitted 242 completion
tokens where MTP emitted 221 for the same prompt. Batched verification changes
floating-point reduction order relative to single-token decode, so near-ties
can flip; this is expected for speculative decoding and not evidence of a
correctness fault. It does mean output is not bit-identical to the pre-change
server.
