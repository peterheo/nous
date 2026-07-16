# M5 Verification — Retrieval

- **Verified:** 2026-07-11
- **Commit verified:** `d1f9b22 M5: hybrid memory retrieval`
- **Suite state at verification:** 54 passed (8 M5 cases); `ruff check` and `ruff format --check` clean
- **Verdict:** complete and correct; no revisions required

## Method

Line-by-line review of `harness/memory/retrieval.py` and the M5 changes to
`harness/store/{db,memories}.py`, `harness/jobs/worker.py`, and
`harness/api/app.py`, checked against BUILD_SPEC §6.3 (all six steps) and
§6.1's retrieval failure behavior. The RRF fixture arithmetic was re-derived
by hand and matches the test's expected scores and ordering.

## Acceptance criteria (BUILD_SPEC §8, M5)

| Criterion | Evidence |
|---|---|
| RRF ordering matches a hand-computed fixture | `test_rrf_order_matches_hand_computed_fixture` — `score = Σ 1/(rrf_k + rank)`, one-based ranks; expected scores (`1/61 + 1/62`, …) asserted explicitly and independently re-derived during review |
| Filters exclude tombstoned/superseded rows | `test_filters_and_per_subject_dedup_keep_only_best_current_row` — tombstoned, superseded, and disallowed-sensitivity rows outscore the survivors and are still excluded |
| Per-subject dedup keeps one row | same test — first (highest-ranked) eligible row per `subject_key` wins |
| Zero-result query injects nothing | `test_zero_result_query_returns_empty_without_padding` (direct) and `test_zero_result_chat_injects_no_memory_block` (through `/chat`) |
| Session-A fact injected for a paraphrased probe in a new session | `test_fact_from_session_a_is_injected_for_paraphrased_probe_in_session_b` — full pipeline: chat commit → worker runs extract then embed → paraphrased probe in a new session receives exactly one retrieved-memory block |

## Additional checks

- Tie-breaking follows §6.3 step 5 exactly (fused score → source-trust →
  recency → deterministic ID fallback) via chained stable sorts.
- Retrieval runs under the spec's 2 s deadline; failure and timeout both
  degrade gracefully — chat still returns 200, `degraded_retrieval` event
  records only `{reason: error|timeout}` (parametrized test); no queries or
  exception text leak into events.
- Embed job re-checks inside the write transaction that the memory is still
  current and non-tombstoned, so supersession racing an embed job cannot
  resurrect a stale vector.
- `memories_vec` created at startup with the configured dimension; a
  dimension mismatch against an existing table refuses to start.
- Raw user text never reaches the FTS query grammar — queries are rebuilt
  from quoted word tokens joined with `OR`.
- sqlite-vec extension load is scoped (`enable_load_extension` toggled off
  immediately); dependency is on the allowlist.
- M4's supersession test updated to use the real vec APIs instead of a
  stand-in table.

## Findings (non-blocking, accepted)

1. The selection budget counts memory values only, while the rendered
   context block adds label overhead, so the assembler's separate
   retrieval-block budget can still drop an admitted memory at the margin.
   Documented honestly in DECISIONS.md; both budgets are the same
   configured number.

## Revisions made during verification

None.
