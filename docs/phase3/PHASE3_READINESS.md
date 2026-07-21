# Phase 3 Readiness — Entry Gate Closure Record

Historical operating plan, closed 2026-07-13. Authority:
`BUILD_SPEC_PHASE3.md` §0 (entry gate) and `PHASE2_GATES.md` (measurements
of record). All five gates passed, M8 opened, and M8–M12 were subsequently
implemented and verified. `PHASE3_GATES.md` now tracks readiness for Phase 4.

## Gate status

| # | Gate | Status | What closes it |
|---|---|---|---|
| 1 | ≥ 90% recall on real golden set (≥ 50 user-stated facts) | **PASS 2026-07-13** — 51/54 (94.4%) live with relevance admission enabled | Re-run after retrieval/model changes |
| 2 | ≤ 5% irrelevant/stale injected memories on sampled turns | **PASS 2026-07-13** — 41 post-fix judgments, 0 irrelevant/stale (0.0%) | Re-run after retrieval/model changes |
| 3 | Zero secrets in the memory store | **PASS** | Re-check trivially at gate time |
| 4 | Deletion propagates within one consolidation cycle | **PASS** — §5.1 amendment + in-transaction digest scrub | — |
| 5 | p95 latency within target, n ≥ 50 per mode | **PASS 2026-07-13** — simple p50/p95 0.60/3.22 s, memory 3.08/6.18 s (n=50 each, relevance admission enabled) | — |

## Why the corpus and sampling gate Phase 3

Recorded so the rationale outlives the conversation that produced it.

**What the corpus is.** Each `facts_user.jsonl` line is a permanent test
case: the golden runner seeds the fact, embeds it, and fires the probe
through the real production retrieval path (FTS, vector KNN, RRF,
filters, dedup, budget), checking the right memory returns. Recall is
the fraction of your facts recovered when asked the way you actually
ask. Per design §15.1 it re-runs after every change to extraction,
retrieval, embeddings, or models — it is the standing regression
instrument for the product's core property, not a one-time gate check.

**Why real facts when the synthetic corpus already scores 100%.** The
synthetic set proves the machinery (indexes, fusion, filters). It cannot
prove the product, because its facts and probes were co-written with
convenient lexical overlap. The real corpus carries the properties that
break retrieval in practice: your phrasing, your topic distribution,
probes written from how recall actually fails ("what do I call my
sibling", not the fact restated), subjects that collide, facts that
change. 90% there predicts behavior; 100% on synthetic predicts only
"not broken". This is also why probes are never model-generated — a
model-authored paraphrase converts the gate into a self-test.

**Why this gates Phase 3 specifically.** Phase 3 changes what a memory
error costs. In chat, a missed or stale injection is a wrong answer you
notice and shrug at. The agent loop consumes the same memory as ground
truth for action: the core digest and retrieved facts sit in every
planning context, and plans execute against the filesystem. Confirmation
gates protect against *unauthorized* actions — not against a confidently
authorized action premised on a fact memory got wrong. An agent that
mis-remembers doesn't answer wrong; it does wrong. Gates 1 and 2 are the
measured evidence that recall is true and injection is clean under real
use, before the memory layer gets hands.

**The corpus outlives the gate.** Phase 4's sophistication ledger keys
off it: the reranker's attribution test reads the golden report's
per-probe results, and any future embedding or memory-framework decision
is settled A/B against the same facts. Every probe written this week is
a question the project can ask forever.

## Historical pre-gate permissions (BUILD_SPEC_PHASE3 §0)

The permissions and prohibitions in this section describe the period before
the gate closed. They are retained as an audit record and are no longer the
current implementation boundary.

1. **M8–M12 acceptance tests.** Explicitly allowed ahead of the gate.
   Substantial and fully specifiable against the fake today: task
   state-machine transitions, plan-validation rejections, the
   crash/checkpoint kill matrix, confirmation binding, the 13 agent
   scenarios.
2. **Plan-production prototyping in scratch.** M9's plan schema is the
   least-proven assumption in the Phase 3 spec. Throw real goals at
   Qwen3.6-27B via `response_format json_schema` before building the loop
   on top of it. Scratch only — nothing committed.
3. **Fake scripted-decision sequences** (`llm/fake.py`). Test
   infrastructure with no runtime surface; **LANDED 2026-07-11**, including
   ordered per-schema responses, one-call structured failures for repair
   tests, exhaustion detection, and a `DECISIONS.md` note.

**Not permitted at that time:** committing any non-test Phase 3 runtime code —
migration 0002, `harness/agent/*`, `store/tasks.py`, `tools/write.py`,
task endpoints, P1 scheduling.

## Path to the gate

### Step 1 — Model switch (one session) — **DONE 2026-07-11**

Completed with the stack remote: Qwen3.6-27B-UD-Q4_K_XL on
`peter-sys:11235` (`-c 16384`, no thinking leakage, `json_schema`
verified), nomic f16 on `peter-sys:8888` (768-dim, norm 1.0, prefixes
unchanged). Live smoke, live golden (50/50), and the extraction spot
check all passed; subject-key guidance added and verified before corpus
accumulation. Step 2 completed the same day (numbers in the table and in
`PHASE2_GATES.md`). Original checklist kept below for reference.

- Generation: Qwen3.6-27B on port 11434. Disable thinking mode explicitly
  (per model card; e.g. `--chat-template-kwargs '{"enable_thinking":
  false}'`) — do not rely on the json_schema grammar to suppress it. Use
  `-c 16384` if unified memory allows; Q4_K_M needs roughly 16 GB plus KV
  cache.
- Embeddings: switch to `nomic-embed-text-v1.5.f16.gguf` (same 768
  dimensions — no schema change; eliminates quantization as the ordering
  suspect). A different embedding model (1024-dim) is a deliberate
  migration — only if the real corpus shows recall@8 misses.
- Update `[llm] model` in `config.toml`; re-run `pytest -q -m live`, the
  live golden run, and a short extraction-precision spot check (the
  deterministic filters kill the known junk patterns; a 27B may fail in
  new ways worth eyeballing before corpus accumulation starts).

### Step 2 — Gate 5: latency — **DONE 2026-07-11**

Measured at n = 50 per mode on the peter-sys stack: simple p50/p95
0.65/1.35 s, memory-augmented 0.52/0.72 s, all augmented answers grounded
in seeded memories. Numbers in `PHASE2_GATES.md` (narrative and auto
block). Re-measure with `python -m harness.eval.latency` if the models
change or contexts grow toward the full budgets.

### Step 3 — Gates 1 and 2: real usage (1–2 weeks, in parallel with tests)

- Use the assistant daily for real conversations.
- **Corpus:** every time you state a durable fact, append a line to a
  personal `tests/golden/facts_user.jsonl` (same `{fact, source_turn,
  probe}` shape; write the probe as a natural paraphrase, not a keyword
  echo). Keep it out of the synthetic file so the two scores stay
  distinguishable. Gate 1 runs the golden evaluator against this file on
  the live stack once it holds ≥ 50 facts.
- **Sampling (tooling landed 2026-07-11):** at the end of each day run
  `python -m harness.eval.review` — it walks that day's injected
  memories (recorded on `turn_committed` events) and takes r/i/s
  keystrokes; verdicts append to `data/injection_judgments.jsonl`. Then
  `python -m harness.eval.gates` refreshes the auto block in
  `PHASE2_GATES.md` (add `--live` to also re-run the golden evaluation
  once the corpus exists; `python -m harness.eval.latency` re-measures
  gate 5). Gate 2 needs the irrelevant rate ≤ 5% over at least ~40
  judged injections.
- Delete and pin things as you naturally would — this exercises gate 3
  and 4 behavior under the new model as a side effect.

### Daily workflow (recording the metrics)

All commands from the repo root, with the harness running for chat:

```bash
.venv/bin/python -m harness.cli.chat            # use it normally
.venv/bin/python -m harness.eval.corpus harvest # evenings: turn stored facts into
                                                # corpus lines; YOU author each probe
.venv/bin/python -m harness.eval.review         # evenings: r/i/s per injection
.venv/bin/python -m harness.eval.gates          # refresh the PHASE2_GATES auto block
.venv/bin/python -m harness.eval.gates --live   # once the corpus exists: + fresh recall
```

(`corpus add` appends a fully manual line; `corpus count` shows progress
toward 50. Harvest drafts the fact from the stored memory and resolves
the source turn automatically. Probes are user-authored by default;
since 2026-07-13 they may be assistant-authored at the user's election —
each line records `probe_author`, and the standing obligation is to skim
assistant-authored probes and reword any that don't sound like you. The
gate-1 record must state the authorship mix.)

Recording is automatic; the two human inputs are the corpus lines
(probes must be honestly yours) and the r/i/s verdicts. Verdict logs and
reports live under `data/` (gitignored); the summarized numbers land in
the auto block. Five PASSes in that block = the entry gate is satisfied.

### Step 4 — Close

When all five gates are green with numbers recorded in
`PHASE2_GATES.md`, note the date there and in this file, then begin M8
per `BUILD_SPEC_PHASE3.md` §8 — acceptance tests first, as always.

**Closed 2026-07-13.** All five gates recorded passing in
`PHASE2_GATES.md` (gate 1: 51/54 = 0.94 on the real corpus; gate 2: 41
verdicts, 0.0% irrelevant; gates 3/4/5 as recorded there). The
`BUILD_SPEC_PHASE3.md` §0 entry gate is satisfied; M8 may begin.

## Standing cautions

- The gates are the product: live validation already caught a design flaw
  (deletion-vs-review) and extraction failures that offline tests could
  not see. Phase 3 adds an agent loop and filesystem writes on top of
  this layer — do not weaken the gate to get there sooner.
- A model swap invalidates live measurements, not the offline suite. If
  the generation or embedding model changes again mid-accumulation,
  restart the gate-2 sample tally (the corpus itself keeps).
