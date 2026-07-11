# Phase 2 Gate Measurements

Live validation and gate measurement performed 2026-07-11 against real
llama.cpp servers, per the post-M7 plan. This is the measurement record the
design doc's §15.3 Phase 2→3 gate requires; it complements the offline
verification reports (`M*_VERIFICATION.md`).

## Environment

- Generation: `llama-server` (Homebrew) with Phi-4-mini-instruct Q4_K_M on
  Metal, port 11434, `-c 8192`
- Embeddings: nomic-embed-text-v1.5 Q8_0 (768-dim, matching
  `[embeddings].dimension`), CPU, `--pooling mean`, port 11435
- Harness: `uvicorn harness.api.app:app` from an isolated scratch workdir;
  all servers started with the README's documented commands
- `pytest -q -m live`: **passed** (real chat completion + real 768-dim
  embedding round-trip)

## Gate-by-gate status

### 1. ≥ 90% recall on the golden set — PROVISIONAL PASS

- Offline (fake embeddings): 50/50, recall 1.0.
- **Live (real embeddings): 50/50, recall 1.0** at cutoff 20, 1.5 s total
  for the full run.
- Stricter semantic-only probe (8 facts, paraphrases sharing no keywords,
  so FTS contributes nothing): 8/8 recall@8, but only 2/8 top-1 — ranking
  quality through the vector path is weak.
- Caveats: the 50-fact corpus is synthetic with lexical anchors; the real
  hand-maintained corpus (design §15.1: facts the user actually stated)
  still needs to accumulate through usage before this gate is final.
- **Tuning lead (followed up 2026-07-11):** task prefixes
  (`search_query: ` / `search_document: `) are now applied on every
  embedding call (config-driven, empty by default, nomic values in the
  deployed config). Re-measurement was honest but flat: semantic-only
  top-1 stayed 2/8 with recall@8 still 8/8, and vector norms are exactly
  1.0 (so the L2 index is cosine-equivalent and the metric is not the
  issue). The prefixes stay as the model's documented input format; the
  remaining ordering weakness is embedding-model quality at this
  quantization. Escalate to a stronger quant (f16) or a different
  embedding model only if the real usage corpus ever shows recall@8
  misses — ordering below the injection cutoff does not affect the gate.

### 2. ≤ 5% irrelevant/stale injected memories on sampled turns — MITIGATIONS LANDED, LIVE MEASUREMENT PENDING

**Follow-up 2026-07-11:** §6.4 gained three deterministic filters (steps
0/1a/1b): smalltalk turns skip extraction entirely, interrogative source
sentences are rejected, and values sharing no contentful token with their
span are rejected. Every junk memory and the provenance-laundering case
observed live would now be blocked deterministically. The gate itself
still requires sampled-turn measurement from real usage with the improved
extractor. The original finding is preserved below for the record.

Not formally measurable without sustained usage and human sampling, but the
live session already shows the risk concretely: Phi-4-mini stored junk from
small talk — `user_satisfaction: positive` (span "thanks"),
`greeting: Hello!`, `user_request: okay please continue` — despite the
§18.2 prompt forbidding transient statements. These junk memories were then
retrieved and injected into later turns. The deterministic pipeline
(verbatim/secrets/tombstone/trust) held; the model's storage judgment did
not. This is the design doc's predicted "measure, then iterate extraction
quality" work, and it is the main blocker for this gate.

Also observed: a probe *question* became the provenance span for a
re-extracted fact (`favorite_tea` superseded with span
"What kind of tea do I like?", value echoed from the assistant's answer).
The verbatim check passed because the span is genuinely in the user turn,
but the value originated with the assistant — a provenance-laundering
pattern worth a deterministic countermeasure (e.g., require value tokens to
overlap the span) in the extraction iteration.

### 3. Zero credential/secret strings in the memory store — PASS

Secrets detector run over every stored row (value, source_span,
subject_key) after the live session: zero matches. All M4 rejection
fixtures also pass offline.

### 4. Deletion propagates within one consolidation cycle — PASS (tension resolved 2026-07-11)

**Resolution:** the §5.1 deletion contract was amended — deletion now
deterministically scrubs matching lines from the served core digest inside
the same transaction (no model call), while the queued rebuild and review
rules stay unchanged. Covered by `tests/m6/test_deletion_amendment.py`,
including crash rollback. The original finding is preserved below for the
record.

Index propagation verified live through the HTTP API: value blanked,
tombstone row present, FTS row gone, vec row gone, not listed — all
immediately, in one transaction. The deleted fact was **not** re-extracted
(tombstone held).

However, the deleted fact initially kept appearing in chat because it was
baked into the **served core digest**, and the deletion-triggered rebuild
was held at `pending_review`: Phi-4-mini's rebuild output was garbage (it
echoed the prompt scaffold), the diff exceeded `large_diff_fraction`, and
the M6 review gate — correctly — kept serving the old version. Two correct
mechanisms compose into a stall: **deletion propagation to the derived
digest can be blocked indefinitely behind user review.** The designed
resolution works (a user edit via `PUT /core-memory` immediately produced a
clean served digest; the deleted fact no longer surfaces anywhere), but
"within one consolidation cycle" is only guaranteed when the rebuild
auto-applies.

Design decision needed (deferred, requires a spec amendment): exempt
deletion-triggered rebuilds from the review hold, or blank derived digest
lines mentioning a deleted subject at deletion time. Related bookkeeping
wrinkle: a superseded pending candidate blocks further automatic
consolidations until approved, even after a later user edit has replaced
it.

### 5. p95 latency within target — PASS (small sample)

| Mode | Target p50/p95 | Measured (n) |
|---|---|---|
| Simple assistant | ≤ 6 s / ≤ 12 s | p50 0.47 s, max 0.93 s (5) |
| Memory-augmented | ≤ 15 s / ≤ 30 s | p50 0.60 s, max 0.83 s (2 probes) |

Samples are too small for a real p95, but the worst observation is 13×
under the p95 target on this hardware. Latency is not the risk; re-measure
once contexts grow (larger digests, summaries, more retrieval).

## Model-quality findings (Phase 2 iteration backlog)

1. Extraction over-stores transient content — tighten the extraction
   prompt (few-shot negatives) and/or add a deterministic transient-turn
   pre-filter; consider a stronger model for the extract job only.
2. Assistant-echo provenance laundering (see gate 2).
3. Consolidation prompt echo — Phi-4-mini returned the prompt scaffold as
   the digest; the review gate caught it, but digest quality needs a better
   prompt or model. It also occasionally echoes context-block labels in
   chat responses.
4. Embedding task prefixes for nomic-embed (see gate 1).

## Verdict

The **harness mechanics pass every gate they can pass today**: retrieval
recall (offline and live), zero secrets, index-level deletion propagation,
and latency, with the live smoke green. What stands between here and the
Phase 2→3 gate is not code shipped in M1–M7 but (a) extraction/consolidation
quality with the current local model, (b) a real usage-accumulated golden
corpus, and (c) one design decision on deletion-vs-review interaction. This
matches the design doc's expectation that Phase 2 ends with measurement and
iteration, not construction.
