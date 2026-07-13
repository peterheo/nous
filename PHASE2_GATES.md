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

### 1. ≥ 90% recall on the golden set — PASS (closed 2026-07-13)

**Closure:** the real usage-accumulated corpus reached 54 facts the user
actually stated (probe authorship mix: 29 user-authored, 25
assistant-authored per the 2026-07-13 provenance decision, each skimmed
and reworded by the user where needed). Live recall@20 on the deployed
Qwen3 stack with relevance admission enabled: 51/54 = 0.94, above the
0.90 target. The synthetic-corpus caveat below no longer applies; the
original provisional record is preserved for the record.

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

### 2. ≤ 5% irrelevant/stale injected memories on sampled turns — PASS (closed 2026-07-13)

**Closure:** the post-fix judgment window (opened 2026-07-13T04:39:29Z,
after the relevance-judge admission pass, retrieval-intent routing, and
the template-safe assembly / judge-deadline fixes) accumulated 41 human
r/i/s verdicts on real injected memories: 41 relevant, 0 irrelevant or
stale (0.0%, limit 5%), 0 skipped. The measurement history below — the
96.6% failure, the embedder migration, and the admission iteration — is
preserved for the record; it is what produced the pipeline this window
measured.

First real sample (n = 89 judged injections): **3 relevant, 86
irrelevant — 96.6%**, versus the 5% limit. Mechanical cause: the §6.3
pipeline has no relevance floor — vector KNN always returns k nearest
regardless of distance, the FTS arm matches any shared token, and up to
`max_injected` slots fill on every retrieval-on turn, so with a ~28-row
store nearly the whole store injects into every substantive turn.

Attribution test (embedding cosine over all 89 labeled pairs, live
embedder): relevant pairs 0.406–0.441; irrelevant pairs 0.322–0.540 —
**complete overlap, irrelevant max above relevant max**. No threshold
separates them, so a §6.3 relevance-floor amendment is useless with the
current embedder. Combined with the prefix-invariant 2/8 top-1
paraphrase ordering already recorded under gate 1, this fires the
documented escalation: **the embedding model is the bottleneck**
(nomic-embed-text-v1.5 cannot discriminate topical relevance between
short personal facts and conversational turns). Next step is the
documented deliberate migration — a stronger embedder (e.g.
Qwen3-Embedding-0.6B, 1024-dim: vec table rebuild, dimension + prefix
config, full re-embed), then re-derive a relevance floor from these
same labels and re-measure on a post-migration judgment window.
Caveat recorded honestly: n = 3 relevant pairs is thin; the migration
decision rests on the combined evidence, not this sample alone.

The cumulative tally is permanently weighted by this era; post-migration
measurement uses a dated window, recorded here when it starts.

**Migration executed 2026-07-12.** Qwen3-Embedding-0.6B f16, 1024-dim,
last pooling (first deployment ran mean pooling — caught behaviorally and
corrected), domain instruction prefix chosen by A/B against the 89
labels; 34 memories re-embedded via the new `harness.cli.reembed`. The
migration also exposed that `_fts_query`'s stopword flood was
independently corrupting fusion (fused top-1 2/8 vs vector-only 8/8);
fixed with token filtering. Post-fix verification: paraphrase suite
**8/8 top-1, 8/8 recall@8** (was 2/8 top-1 across both embedders), live
golden **50/50**. The relevance floor stays deferred until a fresh
judgment window on the new stack accumulates (~40+ verdicts from
2026-07-12 onward); the old 3-relevant-pair sample is too thin and too
biased to set a threshold. **Gate-2 verdicts recorded from 2026-07-12
constitute the measurement window.**

**Admission iteration 2026-07-13.** The expanded sample reached 225 labeled
pairs (43 relevant, 182 irrelevant). Re-embedding every labeled query/value
pair on the deployed Qwen3 stack showed complete distance overlap: relevant
L2 0.950–1.222, irrelevant 0.913–1.304; even closest-per-turn was 74.2%
irrelevant. No honest absolute threshold can close this gate. The measured
precision problem therefore triggered a schema-constrained binary admission
pass using the existing resident generation model (no new model, dependency,
or reordering), plus deterministic retrieval suppression for pure assertions.
Extraction eligibility was decoupled so those assertions still become
memories. Live golden with admission enabled is 50/54 (92.6%), and latency
remains green at p95 3.22 s simple / 6.18 s memory (n=50 each). Historical
judgments remain preserved; a timestamped post-fix window now starts fresh and
must accumulate at least 40 real verdicts at ≤5% irrelevant before Gate 2
passes.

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

### 5. p95 latency within target — PASS (re-measured 2026-07-11, n = 50 per mode)

Production stack: Qwen3.6-27B-UD-Q4_K_XL on `peter-sys:11235`
(`-c 16384`), nomic-embed-text-v1.5 **f16** on `peter-sys:8888`. Scripted
replay through the harness API with P2 jobs parked and 10 pre-embedded
memories seeded for the augmented mode.

| Mode | Target p50/p95 | Measured (n = 50) |
|---|---|---|
| Simple assistant | ≤ 6 s / ≤ 12 s | p50 0.65 s, p95 1.35 s, max 3.09 s |
| Memory-augmented | ≤ 15 s / ≤ 30 s | p50 0.52 s, p95 0.72 s, max 0.80 s |

All 50/50 memory-augmented answers were correctly grounded in the seeded
memories — an end-to-end retrieval confirmation on the production stack as
a side effect. (Augmented mode measuring faster than simple is expected:
factual answers are short while smalltalk replies run longer, and the
stable prefix caches well.) Re-measure when contexts grow toward the full
budgets (large digests, summaries, long histories).

**Grounding caveat resolved 2026-07-13:** that grounding evidence was
narrower than it looked — the eval's context shape (fresh session, no core
digest) happened to be the one the Qwen3.6 chat template renders fully. In
real sessions the template silently dropped every system message after the
first two, making all retrieved-memory blocks invisible to the model from
the 2026-07-11 model switch until the template-safe `assemble()` fix
(single leading system message; retrieved/tool blocks in a user-role
message — see `DECISIONS.md`). Latency numbers are unaffected (identical
model calls); a live template-survival test now guards the rendering.

Model-switch revalidation, same date: `pytest -q -m live` passed; live
golden 50/50 (8.0 s total) through the remote embedder with task
prefixes; extraction spot check on Qwen3.6 was clean — smalltalk skipped,
facts stored with verbatim spans, and question/request turns produced
zero candidates from the model itself. One issue found and fixed before
corpus accumulation: generic subject keys (`user`) — the extraction
guidance now mandates stable dotted subject-key paths, verified live
(`profile.location`, `family.sister_name`, `preference.beverage`).
Earlier Phi-4-mini live numbers in this file are historical.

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
5. Retrieval-intent routing misses imperatives (found 2026-07-13, open):
   the router triggers retrieval only on "?" or a `_REQUEST_OPENERS`
   first word, so imperative requests ("Draft an email to my sister",
   "Show me…") skip retrieval entirely — a missed-injection class
   invisible to gate 1 (question-shaped probes) and gate 2 (which only
   judges injections that happened). Symptom to watch: the assistant
   "forgets" on task-shaped requests. Widen the opener list (or route on
   imperative verbs) if observed; matters more once agent-mode goals are
   phrased as imperatives.

## Verdict

**Entry gate satisfied 2026-07-13.** All five Phase 2→3 gates pass with
numbers recorded in the automated block below: gate 1 closed on the real
54-fact corpus at 0.94 recall, gate 2 closed on a fresh 41-verdict window
at 0.0% irrelevant, gate 3 clean, gate 4's deletion-vs-review tension
resolved by the 2026-07-11 §5.1 amendment and covered by the acceptance
suite, gate 5 re-measured green with the relevance judge in the path
(simple p95 3.22 s, memory-augmented p95 6.18 s, n = 50 each). Per
`BUILD_SPEC_PHASE3.md` §0, Phase 3 implementation may begin at M8,
acceptance tests first. The original 2026-07-11 verdict is preserved
below for the record.

The **harness mechanics pass every gate they can pass today**: retrieval
recall (offline and live), zero secrets, index-level deletion propagation,
and latency, with the live smoke green. What stands between here and the
Phase 2→3 gate is not code shipped in M1–M7 but (a) extraction/consolidation
quality with the current local model, (b) a real usage-accumulated golden
corpus, and (c) one design decision on deletion-vs-review interaction. This
matches the design doc's expectation that Phase 2 ends with measurement and
iteration, not construction.

<!-- gates:auto:begin -->
## Automated gate measurements

Generated by `python -m harness.eval.gates` at 2026-07-13T14:30:00.029238Z. Numbers
only; judgments and narrative remain human-authored elsewhere in this
file. Gate 4 is covered by the acceptance suite, not this block.

- Gate 1 (PASS): corpus 54/50 facts; recall 51/54 = 0.94 (target ≥ 0.90, measured 2026-07-13T14:30:00.023771Z)
- Gate 2 (PASS): window since 2026-07-13T04:39:29Z; 41 judged (minimum 40): 41 relevant, 0 irrelevant/stale (0.0%, limit 5%), 0 skipped
- Gate 3 (PASS): 0 secret-pattern hits across all stored rows
- Gate 5 (PASS): simple p50 0.6 s, p95 3.22 s, max 4.4 s (n=50, target ≤ 6/12 s); memory-augmented p50 3.08 s, p95 6.18 s, max 8.2 s (n=50, target ≤ 15/30 s)
<!-- gates:auto:end -->
