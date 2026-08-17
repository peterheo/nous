# Phase 8 Enablement Evidence — Re-measurement

- **Measured:** 2026-08-17T16:40:00Z
- **Status:** **NOT A RATIFICATION** — measurement only. It does not set
  `[lifecycle].enabled`, confirm a placeholder, open a milestone, or amend a
  stop line. Confirming or replacing each threshold is the operator's act and
  belongs in `DECISIONS.md`.
- **Duty discharged in part:** DECISIONS.md 2026-07-24 binds *"before
  `[lifecycle].enabled` is ever set `true`, the waived evidence must be
  re-measured and every provisional threshold confirmed or replaced against the
  then-real corpus."* This memo supplies the measurements that decision asks
  for. It does not supply the decision.
- **Method:** read-only SQL against a `mode=ro&immutable=1` handle on the live
  container database (`/var/lib/docker/volumes/nous_nous_data/_data/harness.db`),
  plus one classifier probe against the live vLLM generation server. Nothing was
  written to the store.

## Why this was measured now

`docs/project/TODO.md` item 1: `weather.barcelona.current` reads "Barcelona …
current weather is 84°F" and is retrievable as current three days after it was
written. The first question that memo asks — how many rows carry
`validity_class = 'durable'` on obviously volatile subject keys — has an answer
that reframes the defect.

**All 400 memories in the store carry `validity_class = 'durable'`.** Not most:
all. `memory/extraction.py:400` hardcodes the class and skips `assign_validity`
entirely while `[lifecycle].enabled = false`. There is no classifier making bad
calls here; there is no classifier running.

## Gate item 2 — tenure and external-memory count

| Placeholder | Measured 2026-08-17 | Verdict |
|---|---:|---|
| `[ingest].enabled = true` for ≥ 28 days | 25.93 days from the first durable external memory (`2026-07-22T18:20:21Z`); 28.97 days from the first `ingest_items` row (`2026-07-19T17:16:41Z`) | **NOT MET** on the anchor the entry memo used |
| ≥ 100 external-provenance memories | 310 total (279 `external_document`, 31 `external_calendar`); 244 live | **MET, 3.1×** |

The 2026-07-22 entry memo fixed the duration anchor at the first durable
external memory and derived `2026-08-19T18:20:21Z` as the earliest possible
acceptance. That date is **two days away**. The count placeholder is met
comfortably; the duration one is not met yet on its own stated anchor, and
choosing the `ingest_items` anchor instead would meet it — which is a decision
about which anchor governs, not a measurement, and so is left to the operator.

## Gate item 3 — time-bounded content

| Evidence | Count |
|---|---:|
| Live rows (retrievable: `valid_until IS NULL AND tombstoned = 0 AND lifecycle_status = 'active'`) | 321 |
| Of those, point-in-time readings that are already false | **59** (58 weather, 1 air quality) |
| Rows closed by supersession (`valid_until` set) | 74 |
| `memory_review` rows | 0 |

The 59 are the concrete form of the defect: `weather.barcelona.current`,
`weather.madrid.current`, `weather.falls_church_va.current_conditions`,
forecasts for days now past. Every one is `durable`, `active`, unexpiring, and
reachable by retrieval today.

## The finding that decides whether enabling helps

**External ingest writes carry no validity class at all, enabled or not.**

`ingest/pipeline.py:20` — `INGEST_EXTRACTION_SCHEMA` has no `validity_class`
field, so the ingest extraction call never asks the model for one.
`store/ingest.py:493` calls
`memories.write_external_candidate_in_transaction`, whose signature
(`store/memories.py:680`) accepts no `validity_class` and no
`lifecycle_valid_until`; the insert takes the column defaults, `durable` and
`NULL`. Phase 8's classification (`memory/lifecycle.py:assign_validity`) is
wired into `memory/extraction.py` only — the conversational path.

All 59 stale rows are `source_type = 'external_document'`, written by the
ingest path.

**So flipping `[lifecycle].enabled = true` would not have prevented a single
one of them, and will not prevent the next one.** Any plan that treats
enablement as the fix for TODO item 1 is mistaken.

Whether that gap is a spec deviation or an intended scope boundary is a
governance question, not a measurement, and this memo does not settle it. What
can be said from the text: §6.1 assigns validity on "the existing
schema-constrained control calls" without exempting external ones, and §6.2's
ranking rule — *"human-stated facts never decay below external memories of
equal age"* — presupposes external rows carry a class that can decay. Neither
line names the ingest call. A repair here is new code on an external-memory
path and needs the remove/repair/augment decision and a `DECISIONS.md` entry
before it is written.

## Would the classifier be right, if it ran?

Probed against the live generation server (vLLM, the engine in service):
20 real spans from the live store — 12 point-in-time weather/air-quality rows,
8 `user_statement` rows — each given `VALIDITY_GUIDANCE` and the
`validity_class` enum exactly as `extraction_schema(lifecycle_enabled=True)`
would.

| Half | Result |
|---|---|
| Deterministic date/duration rules (`_parse_explicit_date`, `_parse_duration`) | **0 of 20 spans matched** |
| Model enum | **12 of 12** point-in-time rows returned `volatile` |

Two of the three `user_statement` rows the probe expected to be `durable` came
back `volatile`, and the model was right both times: they are the Barcelona
trip dates, "August 31st to September 4th" — an arrangement over within weeks,
which is `VALIDITY_GUIDANCE`'s own definition of volatile. The genuine
disagreement is one row, `travel.history.considered_destination`.

Two consequences:

1. **The model half works on this corpus.** If the field were asked for on the
   ingest path, these rows would be classified `volatile` rather than `durable`.
2. **The deterministic half is inert on this corpus.** It matches only
   "until/through <date>" and "for the next N days/weeks/months"
   (`memory/lifecycle.py:26-35`). Real spans — "Forecast issued on
   2026-08-15T14:13:00+00:00", "As of Aug 09, 2026 4:48 PM", "I'll be in
   Barcelona from August 31st to September 4th" — match none of them. §6.1's
   "rules-first, model for the residue" design is, in practice on this corpus,
   model-only. That does not make it wrong, but the safety argument for the
   placeholders assumed a deterministic majority that does not exist.

## Threshold re-measurement

| Threshold | Shipped | Corpus evidence | Recommendation |
|---|---:|---|---|
| `volatile_horizon_days` | 30 | 74 supersession-closed rows: median lifetime **0.02 d**, p90 **5.84 d**, max **19.04 d**; 57 of 74 closed inside one day. The dominant volatile population is hourly weather, wrong within hours. | **Replace.** 30 days keeps a false "current weather" row live and undecayed for a month. Evidence supports single digits; 7 covers p90 with margin. Operator's call. |
| `seasonal_horizon_days` | 180 | Store is 36.5 days old at its oldest live row. Nothing in it can exercise a 180-day horizon. | **Unmeasurable today.** Retain as provisional and say so; do not record it as confirmed. |
| `staleness_halflife_days` | 90 | Applies only to `volatile`/`seasonal` rows (`lifecycle.py:163`), of which there are **zero**. Oldest live row is 36.5 days, so a 90-day half-life has never applied to anything. | **Unmeasurable, and structurally suspect.** A half-life of 90 against a horizon of 30 means a volatile row is flipped `stale` by the sweep having decayed to only 0.79 — the ranking factor never does meaningful work before the status flip overrides it. Re-derive it *from* the horizon rather than independently. |
| `digest_max_items` | 20 | `contradiction_items` = 0, `contradiction_digests` = 0, `memory_review` = 0. Detection has never run. | **Unmeasurable today.** Retain as provisional. |
| Gate: 28-day tenure | 28 | 25.93 d / 28.97 d depending on anchor | Met on 2026-08-19 on the entry memo's anchor. |
| Gate: 100 external memories | 100 | 310 | **Confirm.** |

Three of the four numeric thresholds cannot be confirmed against this corpus
because nothing in the store has ever been anything but `durable` — which is
circular, and worth stating plainly: the corpus cannot validate lifecycle
thresholds until the lifecycle has run. The honest disposition is to confirm
what the evidence reaches (the count gate, the volatile horizon) and to keep
the rest provisional with the reason recorded, rather than to convert "not
falsified" into "confirmed".

## Still owed before `[lifecycle].enabled = true`

1. **Gate item 1's posture-report regeneration**, owed since 2026-07-24 at "the
   next version-update ceremony" and not performed here.
2. **The operator's re-ratification** against this memo, recorded in
   `DECISIONS.md` — including which duration anchor governs and which
   thresholds are confirmed versus replaced versus retained-provisional.
3. **The remove/repair/augment decision on the ingest path.** Without it,
   enabling the switch changes nothing about the 59 rows or their successors.
4. **The 59 existing rows.** No classifier fix retires them; they are a data
   action, and the operator directed on 2026-08-17 that they stay in place for
   now.
