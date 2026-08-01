# Latency Investigation and Repairs — 2026-08-01

Prompted by "a web query takes 200 seconds; scheduling a calendar event takes
minutes". Four items were identified; three are done, one is blocked by host
state and must not be attempted until that is fixed.

## Where the time actually goes

Event-stream attribution of `task_64b8ac4a` (456s):

| share | phase | count | avg |
| ---: | --- | ---: | ---: |
| 36% (165s) | retrieval done → tool call issued (the decision LLM call) | 14 | 11.8s |
| 16% (74s) | checkpoint → retrieval done | 13 | 5.7s |
| 15% (68s) | retrieval done → checkpoint | 4 | 16.9s |
| 9% (43s) | waiting for confirmation | 5 | 8.6s |
| — | tool execution | — | below the top 8 |

Tool execution is not the problem. `task_a839c4e1` (532s) shows the same shape
with 24% in confirmations.

Endpoint measurements against the live servers:

- generation decode **35.8 tok/s**, prefill **1241 tok/s** (Qwen3.6-27B
  UD-Q4_K_XL, all layers offloaded, 16384 context)
- embedding **60ms** for one text, 160ms for eight — retrieval is not the cost
- prompt cache warm **0.58s** vs cold **5.7s** on a 6.4k-token context

## 1. The prompt cache never hit — done

`grounding_block()` rendered `iso8601` to the microsecond *inside* the system
message, ~236 tokens in, so two calls a second apart produced different
prefixes and llama.cpp re-prefilled everything after it. `tests/unit/CLAUDE.md`
invariant 4 already forbids exactly this ("per-turn content must never ride in
the system message"); the agent path had no test for it, and the chat path
violated it despite having one.

Split into `grounding_block` (date, weekday, timezone, utc_offset — stable for
a calendar day) and `current_instant_block` (the sub-second instant), the
latter rendered as the last user message before the instruction on both paths.

**Honest sizing.** With the live registry's 12 tools the system message is
~3,918 estimated tokens against the largest real prompt observed in the journal
(10,654 tokens) — so about **37% of a prompt is now cacheable**, worth roughly
3.2s per call at the measured prefill rate, not the full 5.1s gap. At 15–20
calls per task that is ~50–60s off a 456s task: real, but a tenth of the
runtime rather than a quarter. The remaining 63% is `[TASK STATE]` (budget
counters and step status change every step) plus observations, and moving those
would change prompt semantics rather than just layout.

Verified live: the agent system message is byte-identical across two renders at
different step counts and different observations, the clock still reaches the
model, and it sits immediately before the instruction.

The 2026-07-29 incident test was consolidated rather than dropped — the
"exactly one calendar day" and "the offset makes the instant unambiguous"
invariants now assert against the pair the model actually sees, plus a new
assertion that the instant and the day it is read against never disagree.

## 2. The context budget exceeded the server's window — done

`[context].total_budget` was 24000 while llama-server runs `--ctx-size 16384`
and the completion shares that window. Capped at 12000 (16384 − 2048 for
`max_output_tokens_chat`, less margin because `estimate_tokens` is `len//4` and
undercounts JSON).

**This was live, not theoretical.** `job_b5c3ae6b` died at 02:20:41 —
`HTTPStatusError: 400 Bad Request` from `/v1/chat/completions` — 66 seconds
before the container carrying the fix started. It is the same 400 reproduced
by hand while measuring.

Recorded cost: 24000 → 12000 is a real reduction in how much observation
history a prompt can carry. It is forced by the server window, and the better
resolution is raising `--ctx-size`, which is blocked below.

## 3. Speculative decoding — RESOLVED LATER THE SAME DAY

**Superseded by `MTP_SPECULATIVE_DECODING_2026-08-01.md`.** The host was
rebooted (fixing the driver) and llama.cpp was rebuilt b9307 → b10216, which
supports MTP for `LLM_ARCH_QWEN35`. MTP is **self-speculation** — no draft
model is needed, so the vocabulary obstacle described below never applied to
b10216. Enabled and measured at **1.41× on structured JSON**, at a cost of
+1795 MiB of recurrent state buffer. The rest of this section is retained as
the record of the blocked state.

**The GPU driver is in a mismatched state and any restart of `llama-gen` will
bring the model back CPU-only.**

```text
kernel module : 580.159.03   (loaded 2026-07-23, still running)
userspace libs: 580.173.02   (updated on disk since)
$ llama-server --list-devices
ggml_cuda_init: failed to initialize CUDA: forward compatibility was attempted
Available devices:            (empty)
```

The running `llama-gen` (started 2026-07-23 10:01) holds the last working CUDA
context on the host. `nvidia-smi` fails for the same reason, which is also why
free VRAM could not be read and why raising `--ctx-size` was not attempted.

This is a standing hazard independent of any performance work: an OOM, a crash,
or a reboot of that unit costs the GPU until the host reboots. It should be
fixed before anything else here.

Also found while scoping: this llama.cpp build (b9307) shows no MTP support, so
`~/models/qwen36-27b-mtp` cannot be self-speculated; and no small
same-vocabulary draft model is on disk (the only small GGUFs are embedding
models). Speculative decoding therefore needs a draft model downloaded *and*
the driver fixed. `--cache-reuse N` is likewise unset and would help prefix
reuse past a divergence, but it is a launch flag and blocked behind the same
restart.

## 4. Confirmation policy on read-only tools — done

Eleven read-only MCP tools moved from the default `always` to `not_required`;
every mutation kept `always`. Governance and the full reasoning:
`DECISIONS.md`, 2026-08-01.

## State after the work

`pytest -q` 512 passed, 6 deselected. Ruff clean. Deployed and health checked.

Health currently reports **degraded** on `dead=1`: `job_b5c3ae6b` above. Its
task `task_708c892e` has since reached a terminal `failed` state on its own
(`P5_REVISION_PROGRESS` — a revision whose every step was already complete,
the recurring "no legal next move" class, unrelated to these changes and with
no truncation events in its trace). Requeueing a dead job for an
already-failed task is an operator act and was left alone.

## Not measured

No before/after per-decision latency comparison on comparable tasks. The only
post-deploy task was revision-heavy and atypical, so the ~3.2s/call figure is
computed from the measured prefill rate and prefix size, not observed
end to end. The honest next step is to re-run the attribution above on a
normal research task and compare the `retrieval → tool call` average against
11.8s.
