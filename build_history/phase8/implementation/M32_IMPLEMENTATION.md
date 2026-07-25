# M32 — Ranking and digests

- **Date:** 2026-07-24
- **Spec:** `BUILD_SPEC_PHASE8.md` §5, §5.1, §6.2, §6.3, §8 (M32)
- **Tests first:** `tests/m32/` (18 tests) were written before the source
  change, then the implementation was built to green them plus the full
  offline suite.

## What was built

### Staleness-aware ranking (§6.2)

- **`lifecycle.staleness_factor` / `lifecycle.age_days`.** Pure arithmetic:
  `durable` never decays; `volatile` and `seasonal` halve every
  `staleness_halflife_days`. The factor is a function of age and class only —
  trust is not an input, which is exactly why the trust hierarchy survives
  the rescore (a human row and an external row of equal age and class get an
  identical factor, so their relative order is whatever trust-aware fusion
  already produced).
- **`retrieval.search`** multiplies fused RRF scores by that factor and
  re-applies the existing four-key deterministic sort, but **only** while
  `[lifecycle].enabled`. With the switch off the fused list is untouched —
  §9's "no ranking change while disabled" stop line, asserted by comparing
  the disabled call against a call that passes no lifecycle settings at all.
- **`retrieval.judge_relevance`** adds `age_days` (integer) and
  `validity_class` to each candidate in the judge payload, again only while
  enabled; the disabled payload is byte-identical to the pre-Phase-8 surface.
- Both take an optional `now` so tests pin the clock; production passes
  `settings.lifecycle` from the `/chat` retrieval path.

### Contradiction detection and digests (§6.3)

- **`harness/store/contradictions.py`.** `pair_candidates` is deterministic:
  parallel current rows on one subject key (both `valid_until IS NULL`, both
  untombstoned, differing values) ordered by creation, excluding any pair
  already recorded in either order. This is the shape the supersession
  machinery leaves behind when it declines to supersede — the model never
  free-scans the store.
- **`harness/memory/contradiction.py`.** One binary schema-constrained call
  per deterministically-generated pair (§0.3 call 3, the relevance-judge
  pattern): two memories in, `{"contradiction": bool}` out. A
  `StructuredOutputError` or a non-`true` answer records nothing and the pair
  is simply re-detected on a later pass — the conservative failure direction.
  Digest assembly itself is arithmetic, zero model calls.
- **Detection rides existing passes only** — `consolidate.run` and
  `ingest.pipeline.run_for_action` — and is inert unless
  `[lifecycle].enabled`. No new loop, no new scheduler, no new job type.
- **Batching and cap.** `record_pair` appends to the single open digest,
  opening one (with `contradiction_digest_opened`) when none exists, and
  refuses past `digest_max_items`, leaving the overflow pair undigested for a
  later pass. Each recorded pair emits `contradiction_detected` with ids only.

### Operator-only resolution (§5.1, §9)

- **`contradictions.resolve`** applies one resolution in one transaction:
  `superseded_a`/`superseded_b` close the losing row through the existing
  supersession contract's closure (set `valid_until`, drop the vector row,
  emit `memory_superseded`); `kept_both` records the decision only. Nothing
  here deletes, and there is no third mutation path. The item's `resolution`
  and the `contradiction_resolved` event commit in the same transaction, and
  the digest flips to `reviewed` when its last item is resolved.
- **Surfaces.** `GET /lifecycle/digests` (pull-only, with both memories'
  contents so §9's human-fact review requirement can be met),
  `POST /lifecycle/digest/{id}/resolve` (refuses a tool-execution context),
  and `harness/cli/lifecycle.py digest-list` / `digest-resolve`. Digests are
  never injected into context and never pushed.
- **Migration 0010** adds the optional `suggested_resolution` column
  (CHECK-constrained to the three enum values). Storage only: no
  §0.3-enumerated call produces one in v1, nothing but the operator surface
  reads it, and a stored suggestion provably changes no memory state.

## Deviations recorded

1. **Second migration.** 0009 shipped the digest tables; the inert
   suggestion column lands as 0010 rather than an edit to an applied
   migration.
2. **Suggestions have no producer in v1.** §6.3 says the digest *MAY* carry a
   model suggestion; the column and its inert semantics ship, but no code
   path writes one, so v1 adds no fourth model call beyond §0.3's three.
3. **Digest scope is the open digest, not a per-pass batch.** Pairs
   accumulate into one open digest until it is capped or reviewed, which is
   what makes `digest_max_items` a real bound on operator review load.

## Verification

`pytest -q tests/m31 tests/m32` green; full offline `pytest -q` green with
`ruff check .` and `ruff format --check .` clean. M32 acceptance evidence:
fixture ranking flips only with the switch on, human-over-external ordering
provably unchanged by the factor, judge payload age/class fields present only
when enabled, consolidation and ingestion fixtures both producing digested
pairs with events, the cap bounding an open digest, CLI round-trip resolution
through the supersession contract, crash-seam atomicity of a resolution, and
a stored suggestion changing nothing.

Also fixed here: `tests/m31/test_lifecycle_migration.py` staged every
migration except 0009, which broke once 0010 existed (it alters a table 0009
creates). The fixture now stages versions below 9, which is what "a copy of
the production schema" meant all along.
