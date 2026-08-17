# vLLM trial: Qwen3.8-27B W4A16 + fp8 KV + MTP (2026-08-17)

Operator question: can the generation model be served faster by vLLM instead of
llama.cpp, using W4A16 weights, an fp8 KV cache, and MTP self-speculation?

Model-server choice is deployment, not spec-governed (CLAUDE.md), so this is an
operations record rather than a DECISIONS entry. No harness code or config was
changed — see "Why nothing in `config.toml` moved" below.

**Outcome: vLLM is the generation server as of 2026-08-17.** `vllm-gen.service`
is enabled at boot and `llama-gen.service` is disabled; both bind :11235 and
`Conflicts=` keeps exactly one running. 1.35x decode, 2.9x context headroom, all
four live chat probes green, and the `start_task` divergence that blocked adoption
is diagnosed and fixed — it turned out to be a prompt defect that llama.cpp had
been surviving on luck, not a vLLM fault.

Rollback/roll-forward is one command each way, verified live:

```
systemctl start vllm-gen     # Conflicts= stops llama-gen automatically
systemctl start llama-gen    # and the reverse
```

## What was built

Upstream recipe: <https://github.com/syv-ai/qwen38-27b-rtx3090> (single-user
mode). Same card and same model as this deployment, which is why it was used in
preference to the official vLLM recipe — that one ships only NVFP4 (Blackwell)
and FP8 (~27 GB of weights), neither of which runs on a 24 GB Ampere card.

- `/root/qwen-serving/` — venv (Python 3.12.13 from uv; the system default is
  3.14, which vLLM does not support), vLLM **0.27.1**, torch 2.13.0+cu130.
- Checkpoint `dbirks/Qwen3.8-27B-W4A16-AutoRound`, 18.6 GB over 8 shards.
- Both requant steps run: `quant_lm_head.py` (round-trip error 0.0064) and
  `quant_embed.py` (0.0056). These are **not optional** — the repo's
  `single-user/README.md` notes the step also fixes the quant config for the MTP
  head. They shrank shards 6 and 7 from 2542 MB to 1291 MB each.
- `patches/qwen3_5-embed-quant.patch` applied to the installed vllm package.
  Written against 0.27.1 exactly; dry-run clean, both hunks verified present.
  **Reapply after any vLLM upgrade.**
- `/root/qwen-serving/start_vllm_nous.sh` — the repo's single-user launcher with
  four documented deviations for Nous, plus one forced by this card.
- `/etc/systemd/system/vllm-gen.service` — installed, **not enabled**, carries
  the GPU-free `ExecStartPre` gate and `Conflicts=llama-gen llama-muse`.

## Why nothing in `config.toml` moved

`[llm] base_url` is already `http://peter-sys:11235` and `[llm] model` is
already `"local"`. Matching the port and passing `--served-model-name local`
made vLLM a drop-in: the container reached the configured URL and got a 200
without a single config edit. Three flags carry that:

| flag | why |
|---|---|
| `--served-model-name local` | `client.py` sends `model: "local"`. vLLM validates the name and 404s an unknown one; llama.cpp ignores the field. |
| `--default-chat-template-kwargs '{"enable_thinking": false}'` | **Load-bearing.** `client.py` never sends `chat_template_kwargs`; it relies on the server default, which llama.cpp spells `--chat-template-kwargs`. Qwen3.8 defaults to thinking at `xhigh`, so without this every call emits reasoning and blows `max_output_tokens_control` (300). This is also what keeps `[llm].reasoning_headroom_tokens = 0` true. |
| `--override-generation-config '{"temperature":0.4,"top_p":0.9,"top_k":20}'` | `client.py` sends no sampling params on the plain `chat()` path. Without this vLLM reads `generation_config.json` (1.0/0.95), discarding the values set by operator direction on 2026-08-14. `chat_structured()` sends `temperature: 0` itself, so only `chat()` was exposed. |

`VLLM_API_KEY` is deliberately unset: `client.py` sends no `Authorization`
header to the model server, so key auth would 401 every harness call.

## Measured

Both engines, same prompt, same sampling, 1024-token single stream, warmup
discarded (the repo warns the first run after a restart reads 30–50% low).

| | llama.cpp | vLLM | |
|---|---|---|---|
| decode, single stream | **61.3 tok/s** | **82.9 tok/s** | +35% |
| MTP acceptance | 51% (documented) | **76.8%** | pos0 84.3%, pos1 68.5% |
| KV pool | 32768 tokens, q8_0 | 93,934 tokens, fp8 | |
| weights | 16400 MiB | 15.05 GiB | |
| VRAM total | 20781 MiB | 21468 MiB | 2656 MiB free |
| cold start | ~24 s | ~150 s cold, ~40 s warm cache | |

**`run-llm.sh` documents 56.0 tok/s; the same box measured 61.3 today.** The
comparison was nearly published as +48% against the stale figure. Measure the
baseline, do not read it.

vLLM's 82.9 lands almost exactly on the repo's published C1 figure of 81.85.

### Two corrections to earlier analysis in this session

1. **fp8 KV works on Ampere.** It was first argued that `--kv-cache-dtype fp8`
   could not work on SM 8.6 because e4m3 is Hopper-only. The server log reads
   `Using fp8 data type to store kv cache` and `cache_dtype="fp8"`, and the pool
   holds 93,934 tokens. Whether vLLM maps `fp8` to e5m2 on Ampere or dequantizes
   e4m3 storage in the Marlin/FA path was not determined and does not matter
   operationally.
2. **fp8 KV is not pointless here.** The second claim was that it buys nothing
   because the architecture is hybrid and q8_0 was already in use. That reasoned
   from llama.cpp's KV accounting; in vLLM the pool is shared and 48 of 64 layers
   are Gated DeltaNet with a fixed ~49 MB state per sequence, so cache bytes
   convert into capacity directly.

### `--max-model-len` is 32768, not the repo's 150000

150000 does not fit and never did: vLLM refuses to start with *"5.34 GiB KV
cache is needed, which is larger than the available KV cache memory (4.51
GiB) ... estimated maximum model length is 123200."* The repo's 200k-token pool
is from its **batch-mode** table at `--gpu-memory-utilization 0.972`; single-user
mode runs 0.90 and must not be raised (its DeltaNet MTP workspace allocates
beyond vLLM's startup profile and OOMs on long generations).

32768 was chosen over 123200 so the throughput comparison moved one variable.
Raising it costs no memory — pool size is fixed by `GPU_UTIL`, and
`max_model_len` only gates the largest single request — and `[context]
.total_budget` is 24000, so nothing above ~26k is reachable today. **The
available headroom to ~123200 is the strongest reason to revisit this.**

## Compatibility: all three predicted risks cleared

1. **Structured output works.** The real `CONTROL_SCHEMA` and `DECISION_SCHEMA`
   were extracted from the running harness and posted with `strict: true`. Both
   parsed; both produced sensible decisions. vLLM issue #34650 (MTP + structured
   output + reasoning parser dropping `</think>`) did not bite, as expected with
   thinking off.
2. **Thinking is off.** `reasoning_content: None` on every call, structured ones
   included.
3. **Sampling preserved.** Startup log confirms
   `{'temperature': 0.4, 'top_k': 20, 'top_p': 0.9}`.

Two things went right by luck and should not be assumed next time: the patch
matched the installed vLLM version exactly, and dbirks' checkpoint **indexes its
15 `mtp.*` tensors** in `model.safetensors.index.json`. An unindexed MTP file
loads random weights and drafts at 0% acceptance with no error; the measured
76.8% is the proof it did not happen here.

## The decision divergence, diagnosed

Prompt: `"In one sentence, what is a B-tree index?"`, fresh session each time,
through `POST /chat`. The full matrix, run after the `code_settings` repair
below so no cell straddles it:

| engine / variant | agent loop broken | agent loop fixed |
|---|---|---|
| llama.cpp UD-Q4_K_XL | **0/3** task — answered directly | **0/3** task — answered directly |
| vLLM, int8 `lm_head` | **4/4** task — "still running" | **3/3** task — **real answer** |
| vLLM, bf16 `lm_head` | not run | **3/3** task — **real answer** |

Confirmed in the audit record via `chat_task_originated` events.

**The user-visible dead end was the TypeError, not vLLM.** With the loop repaired,
vLLM's originated task actually runs and the inline wait feeds the settled result
back, so the turn now answers correctly. What survives is a latency and capacity
cost, not a wrong answer: ~48 s against ~5 s, plus a worker slot and one of the
session's originations for a question the model already knows. That is exactly
the accounting error CLAUDE.md's *"count what a turn costs, not what it calls"*
trap was written about, so it is a real cost and not cosmetic.

The divergence itself is engine-attributable and deterministic — vLLM 10/10,
llama.cpp 6/6, at `temperature: 0`. Two of the three hypotheses are now
**eliminated by experiment**:

1. **`quant_lm_head.py` — ELIMINATED.** Reverting shard 7 to bf16 (keeping the
   embedding quant and the MTP ignore fix, so only one variable moved) changed
   the weights measurably — 15.05 → 16.22 GiB, KV pool 4.51 → 3.4 GiB — and
   changed the decision not at all. 3/3 either way.
2. **Chat template — ELIMINATED.** The two templates *do* differ materially: the
   unsloth GGUF (183 lines) merges consecutive system messages via a `sysns`
   namespace, while the dbirks HF template (169 lines) only renders
   `messages[0]`. It cannot bite here because `context/assemble.py:3-4` maintains
   a deliberate template-safety invariant of **exactly one system message at
   index 0**, for precisely this reason. Verified rather than assumed: llama.cpp
   `/apply-template` and the HF template rendered through jinja2 produce
   **byte-identical** output for Nous's message shape, `<think>\n\n</think>`
   suffix included. A pre-existing defence, working.
3. **Different weight sets — not the cause either.** See below: the real cause
   was found and it is neither engine's fault.

### The actual cause: the prompt named three of four actions, and not the default

Settled by capturing the real control payload (temporary env-gated dump in
`llm/client.py`, since removed) and replaying it against both engines.

- **Unconstrained**, vLLM answers the B-tree question correctly and fluently. It
  knows the answer and wants to give it.
- **Constrained** by `CONTROL_SCHEMA`, the same prompt yields
  `{"action":"start_task"}` 5/5.
- The grammar is not broken: delete the `start_task` branch and it returns
  `respond` 5/5. Branch order, `oneOf` vs `anyOf`, and `strict` true/false all
  make no difference.
- `logprobs` at the decision token: `start` **-0.8880**, `respond` **-1.0130**,
  `call` -1.5130. **A 0.125-nat margin.** Greedy decoding at `temperature: 0`
  turns a coin flip into deterministic behaviour, and the two quantizations land
  on opposite sides of it.

Then the lever, isolated by swapping only the clause text in the captured payload
(`logprob(respond) - logprob(start)`, so positive means answer directly):

| clause variant | margin | decision |
|---|---:|---|
| production | -0.125 | start_task |
| `AUTO_TASK_CLAUSE` deleted entirely | **+6.313** | respond |
| two sentences, naming neither action | **+2.375** | respond |
| those same two sentences + 400 chars of task-free padding | **+2.250** | respond |
| those same two sentences, naming `start_task` | **-1.500** | start_task |
| production + "do not start a task for something you already know" | -0.750 | start_task |
| a shorter rewrite leading with "answer directly", naming `start_task` | -3.000 | start_task |
| **production + `respond` named** | **+8.750** | **respond** |

**Naming an action by its literal schema spelling primes that token at the
decision position** — worth ~3.9 nats on its own, isolated by rows 3 and 5 which
differ in nothing else. The prompt named `start_task` (here) and `call_tool` /
`call_tools` (in `TOOLS_OFFERED_CLAUSE`) and described the default action only in
prose. Three of four actions primed, and not the one that should win by default.

Two things this rules out, both of which were tried first and measured worse:
**arguing with the model** (an explicit "do not start a task for what you know"
went to -0.750, because it mentions the task again) and **length** (padding the
short clause with 400 task-free characters held +2.250, while a *shorter* rewrite
that named `start_task` reached -3.000).

**Fix:** one sentence of `AUTO_TASK_CLAUSE` rewritten to name `respond`. Nothing
else changed; every load-bearing rule in that clause — no composed goal, report
the observation as your own answer, never send the user elsewhere, do not guess
when the answer must be current — is kept verbatim.

Accepted on eight probes over the captured payload, four of each kind: **8/8
after, 7/8 before**, with all four live/external cases still originating a task,
so this is not blanket suppression. `what is 17 times 23` also stopped spending a
`call_tool` round on arithmetic. Live on vLLM: all four chat probes pass, and the
original prompt now answers in **3 s with no task, 3/3**, against 48 s before.

A new live probe pairs with the existing weather one at
`tests/live/test_chat_probes.py`; read together they pin both directions, since a
fix that merely suppressed origination would pass one and fail the other.

**Residual, not fixed:** `TOOLS_OFFERED_CLAUSE` still names `call_tool` and
`call_tools` while nothing names `respond` on turns where `auto_task` is off. The
same asymmetry, unmeasured, and the obvious next place to look if a turn starts
preferring a tool call over an answer.

## Unrelated production bug found while measuring: the agent loop was dead

Not caused by vLLM, and present on both engines. **Fixed and deployed
2026-08-17.**

```
run_and_reschedule() got an unexpected keyword argument 'code_settings'
TypeError, kind=agent_step
```

- `harness/jobs/worker.py:283` passes `code_settings=self.code_settings`.
- `harness/agent/loop.py:129-141` — `run_and_reschedule` has **no
  `code_settings` parameter**.
- `harness/agent/loop.py:37,57` — `run_iteration` *does* accept and forward it.

M50–M53 threaded `code_settings` through the worker and through `run_iteration`
and missed the wrapper between them. Every `agent_step` job raises immediately:
15 `job_failed` and 5 `job_dead` in one 30-minute window, and tasks expire with
`steps: 0`. The already-expired `task_9fa4f2a7` (the hourly scheduled mail
check) died the same way, so this predates today's work and reaches back to
commit 6d74f24. Phase 13 is dormant (`[code].enabled = false`) — the argument
does nothing functionally, and passing it is still fatal.

**Repaired**, on the operator's decision: `run_and_reschedule` gained the
parameter and forwards it, matching what `run_iteration` already did.
`run_and_reschedule` is a thin wrapper that does real work (the reschedule
branches at `loop.py:154-159`), so it was not a redundant second path to delete.

Red before green, both directions: the new test reproduces the production error
verbatim, passes with the fix, and was re-run with the fix reverted to prove it
still fails on demand. Live verification after deploy — `task_40fd2425` completed
in 3 steps with 1 tool call, zero signature faults since the 13:46 deploy against
20 in the preceding history.

The reason nothing caught it is worth keeping: **every existing test of this path
monkeypatches `run_and_reschedule` with a `*args, **kwargs` stub**, which erases
the signature the fault lived in. `tests/CLAUDE.md` says to mock what we do not
own and lists the worker as *real, always*; a `**kwargs` stand-in for our own
facade violates that. The new test at
`tests/integration/test_worker_agent_dispatch.py` fakes only the model, and it is
the first test anywhere to build a `Worker` in `tests/integration/`.

## Side change kept: `llama-embed` no longer holds VRAM

`/etc/systemd/system/llama-embed.service` gained `Environment=CUDA_VISIBLE_DEVICES=`.
`run-embed.sh` sets `--n-gpu-layers 0`, so no layer was ever offloaded, but the
CUDA build still created a context and cuBLAS workspace costing ~870 MiB of VRAM
for compute done entirely on the CPU. Hiding the device drops that to zero and
llama.cpp falls back to the CPU backend; embeddings verified at 1024 dims after
the change. This matters beyond tidiness — vLLM profiles free VRAM exactly once
and sizes its pool permanently from what it sees.

Cost: llama-embed's ~3.7 GiB working set is resident rather than swapped. It is
also worth recording that this server's steady state is ~3.7 GiB anon + 1.3 GiB
file, reached within three minutes of boot and flat thereafter — **not** a leak,
which is how it was first misread when found at 87 MiB resident with 4.69 GiB
swapped. A fully-swapped idle process is the cheap state; restarting it to
"reclaim" the swap moved 3.6 GiB into the scarce resource and made things worse.
The same reasoning applies to `llama-gen`, which parks ~8.8 GiB of host working
set in swap and should not be restarted to reclaim it.

## What is owed

- **A volatile fact is stored as durable and never expires.** Found while
  verifying the clause fix on llama.cpp: the weather probe answered "It's 84°F in
  Barcelona right now" from `weather.barcelona.current`, a memory written
  **2026-08-14** with `validity_class = 'durable'`, `valid_until = NULL`,
  `expires_at = NULL`. Three-day-old weather served as current. Unrelated to this
  trial and to either engine — a current-weather reading should never classify as
  durable, and `[lifecycle].enabled = false` means nothing would expire it even if
  it did. This is the one probe failure outstanding and it is a memory defect, not
  a prompt or engine one. It does not reproduce on vLLM, which starts the task.
- Whether the clause change also made *llama.cpp* more willing to answer from
  that stale memory is untested — it would need a captured payload for the weather
  turn. vLLM starting the task under the same retrievable memory is evidence the
  clause is not a blanket suppressor, but it is not proof for the other engine,
  and llama.cpp is the rollback path.
- `TOOLS_OFFERED_CLAUSE` still names `call_tool` / `call_tools` with nothing
  naming `respond` (see the residual note above).
- Prefill was never measured on vLLM. It is roughly half this deployment's model
  time, the repo reports ~1210 tok/s against llama.cpp's measured 1254, and a
  decode-only comparison therefore overstates the end-to-end win.
- `vllm-gen.service` is not enabled at boot, by intent.
- Only 2656 MiB of VRAM free: unsloth studio no longer fits alongside vLLM,
  which `run-llm.sh` was explicitly tuned to allow.
