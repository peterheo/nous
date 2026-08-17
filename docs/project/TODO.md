# TODO

Open work items with their evidence, newest first. **Not normative**: no
MUST/MUST NOT authority, no stop-line amendments, nothing here licenses building
ahead of a spec's entry gate. It is a worklist, and an item leaves it by being
done, by moving to `RISKS.md` as a consciously accepted risk, or by being
recorded in `DECISIONS.md` as deliberately declined.

Distinct from its neighbours: `RISKS.md` holds risks accepted and not forgotten,
`PROGRESS.md` records what happened. This holds what has not happened yet.

### 8. The embedding server returns a different vector for the same sentence

**Found 2026-08-17** by the live ceremony run that verified the judge fix, and
unrelated to it. `test_embeddings_are_stable_across_two_calls` fails against
`peter-sys:8888`: "a stable probe sentence" embedded twice differs in **969 of
1024 components**, max absolute difference 7.7e-5, max relative 0.22.

Small in absolute terms, and it predates the judge fix — but the invariant that
test states is that retrieval assumes the same text embeds the same way, and
the usual causes (a nonzero temperature, a changed pooling mode, batch-shape
nondeterminism in the server) are worth naming before deciding the drift is
harmless. Not yet measured: whether it moves any ranking on the golden set.

### 1. A volatile fact is stored as durable and never expires

**The only item here that produced a wrong answer to the user's face.** The
mechanism is repaired and deployed; what remains is the data it already wrote.

Full measurement:
`build_history/phase8/planning/PHASE8_ENABLEMENT_EVIDENCE_2026-08-17.md`.
Dispositions: `DECISIONS.md` 2026-08-17, both entries.

`weather.barcelona.current` reads "Barcelona, Catalonia, Spain current weather is
84°F …", written 2026-08-14, `validity_class = 'durable'`, no `valid_until`, no
`expires_at`, no `lifecycle_valid_until`, `active`, not tombstoned. Three-day-old
weather retrievable as current.

What counting the corpus turned up:

- **All 400 memories carried `validity_class = 'durable'`.** Not most: all.
  `memory/extraction.py:400` hardcodes the class while `[lifecycle].enabled` is
  false. Nothing was misclassifying — nothing was classifying.
- **59 live rows are point-in-time readings that are already false** (58
  weather, 1 air quality), all `external_document`, all retrievable today.
- **The external ingest path carried no validity class at all, enabled or not.**
  `INGEST_EXTRACTION_SCHEMA` had no `validity_class` field and
  `write_external_candidate_in_transaction` accepted none, so enabling the
  lifecycle would not have prevented one of these rows. That was the assumption
  this item was originally written under, and it was wrong.

**Repaired and live 2026-08-17.** The validity field reaches the ingest path as
an augment, and `[lifecycle].enabled = true` with `volatile_horizon_days`
replaced 30 → 7. Verified live: a page carrying both kinds produced
`barcelona.weather.current` → `volatile` with a horizon, and
`barcelona.geography.status` → `durable` with none.

**What keeps this item open: the 59 rows already written.** No classifier fix
retires them — classification applies to rows written from here on, and the
existing corpus is entirely `durable`, which `staleness_factor` never decays and
the sweep never transitions. They remain retrievable and presented as current
for as long as they sit there. The operator directed on 2026-08-17 that they
stay for now; retiring them is a data action through `DELETE /memory`, which
applies the deletion contract and cleans FTS and vectors with it.

Two smaller things were split out of this item and are **not** recorded anywhere
now that the rest of the worklist is gone: three lifecycle thresholds
(`seasonal_horizon_days`, `staleness_halflife_days`, `digest_max_items`) are
retained provisional and explicitly unconfirmed, and the posture-report
regeneration owed since 2026-07-24 is still owed. Both are in `DECISIONS.md`
2026-08-17 if this file is the only thing consulted.

