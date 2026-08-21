# M47 + M48 — Reflective governance, built and adversarially exercised (2026-08-21)

Phase 12 M47 (watches, posture cadence, drafting pipeline) and M48 (adversarial
scenarios, `PHASE12_GATES.md`) were implemented in one session. The phase lands
dormant: `[reflection].enabled = false`, zero watch rows, zero drafts, no HTTP
surface. It amends zero stop lines, as §0.2 requires of it.

## What was built

- `harness/store/migrations/0026_reflection.sql` — `governance_watches` and
  `governance_drafts`. Draft rows carry a status and a workspace path, never
  content.
- `harness/store/reflection.py` — the only SQLite access. `crossed_at` is
  write-once; `record_crossing` refuses a second write rather than re-arming a
  watch whose crossing still awaits §7.1 by hand. `unresolved_record_ids` is
  here rather than in the verifier so the verifier holds no cursor of its own.
- `harness/reflection/watch.py` — crossing detection. The threshold comparison
  stays with the caller: a threshold is operator prose, and a grammar the
  machine parses would make it the reader of ratified text.
- `harness/reflection/verify.py` — five checks (header, non-self-referential
  kind, path confinement, size, record citations), all run even after one fails,
  plus `compose_and_verify`, which commits the row and its event before writing
  the file (§5.1) and writes nothing at all on rejection.
- `harness/eval/reflection_gates.py` — the posture generator. Citations are
  re-verified against the draft *files* at report time, so "100% verification"
  means they still resolve now.
- `harness/cli/reflection.py` — operator-only, store-only. `add` echoes the
  stored `source_line` back verbatim; that echo is v1's transcription check.
- `harness/initiative/classes.py`, `compose.py` — the `governance_digest` class,
  `model_narrative = False`, rendering the inventory on its own skeleton.
- `tests/m47/test_reflection.py` (12) and `tests/m48/test_reflection_adversarial.py`
  (12). `MEASUREMENTS` in the M48 module is the suite's own count of what it
  exercised, and `PHASE12_GATES.md` is rendered from it, so the report cannot
  claim a family the suite stopped running.

## Departures from the spec text

1. **`evaluate_watch(..., crossed: bool)`.** The spec implies detection reads a
   metric. It does not: the caller measures and passes the verdict, because each
   watch kind's metric comes from a different generator and only a threshold
   grammar could unify them. Recorded rather than built.
2. **`max_bytes` is a parameter of `verify_draft`, not a module constant.** It
   comes from `[reflection].draft_max_bytes`, so the gate report can re-verify a
   draft under the same bound the composer used.
3. **Unstorable refusals raise `ValueError` instead of recording a rejected
   row.** A self-referential kind and an exhausted cap cannot be filed: the first
   would need a substituted kind that misnames what was attempted, the second
   would grow the inventory the cap exists to stop growing.
4. **A `watch_registered` event was added** beyond the spec's event list, so
   §6.1's "registering a watch is audited" has a durable record.

## Verification

- `pytest tests/m47 tests/m48 -q` — 24 passed.
- `pytest tests/ -q` — 938 passed, 18 deselected.
- `ruff check harness/ tests/` — clean.
- `docs/gates/PHASE12_GATES.md` — **OFFLINE PASS, LIVE CEREMONY OWED**.

## Owed

The §8 full-series Phase 8–12 `RISKS.md` review and the accompanying Phase 4 §7
sophistication ledger review are operator acts and remain outstanding, as does
any live ceremony: enabling `[reflection]` and registering a watch are two
further operator acts. §6.2's independent recomputation of a `[value:...]`
citation is not built, so a cited number is reported unverified, never verified.
