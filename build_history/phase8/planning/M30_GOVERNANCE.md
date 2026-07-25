# M30 — Governance (no code)

- **Date:** 2026-07-24
- **Mode:** Operator-directed early adoption — entry-gate waiver, recorded as
  the M17 pattern in `DECISIONS.md` (2026-07-24 entry).

## What happened

The operator instructed that Phase 8 implementation begin immediately,
bypassing the entry gate. The gate's unmet evidence items were therefore
waived, not satisfied; this record and the `DECISIONS.md` entry exist so the
bypass is a governed, reversible decision rather than a silent one.

## Gate disposition

Measured state comes from `PHASE8_ENTRY_EVIDENCE.md` (2026-07-22), the most
recent production measurement:

| Gate item | State at ratification | Disposition |
|---|---|---|
| 1. Suite + posture green, risk review | Full offline suite and lint re-run green at this ceremony; posture reports historical PASS, Phase 7's predating live ingestion | Suite/lint satisfied fresh; posture regeneration waived, owed at the next version-update ceremony |
| 2. ≥28 days ingest tenure, ≥100 external memories | ~2 days; 15 rows | **Waived** |
| 3. Evidence memo + operator-qualified real contradiction | Memo present; rescheduled-Calendar pairs `mem_c8c8f850`/`mem_9e6f9e27` and `mem_4581ba40`/`mem_4b015f91` recommended as qualifying | Accepted per the memo's recommendation |
| 4. Re-ratification against evidence | Evidence partial | Performed against partial evidence; all placeholders provisional |

## Risk and ledger review

Every `RISKS.md` row was reviewed at this gate. No status changed: the
2026-07-22 pre-gate recheck (restore drill, Firecrawl double-layer probes,
51/51 confirmation ledger, credential scan, reminder health) remains the
freshest operational evidence and nothing has contradicted it since. Four
rows were added: the Phase 8 built-ahead-of-evidence residual and the three
spec-named rows (wrong-expiry utility loss, partition misassignment, digest
fatigue). The Phase 4 §7 sophistication ledger was reviewed; no metric
trigger is recorded and no Part II item is touched by Phase 8 (§7 of the
spec: untouched).

## Documents changed

- `docs/specs/drafts/BUILD_SPEC_PHASE8_DRAFT.md` → `docs/specs/BUILD_SPEC_PHASE8.md`
  (git mv); STATUS block rewritten to record the waiver; §0 gains the
  entry-gate disposition note.
- `DECISIONS.md`: ratification entry with the waiver's binding compensating
  bounds.
- `CLAUDE.md`: project-status paragraph, drafts list (now Phase 9–12),
  authority order item 7 (renumbering the design doc and CLAUDE.md to 8–9),
  Phase 8 workflow bullet, Phase 8 §9 hard-rule bullet.
- `docs/project/RISKS.md`: four new rows (above).
- `PROGRESS.md`: one paragraph.

## Binding consequences carried forward

1. Every numeric threshold in the spec (28-day duration, 100-memory minimum,
   30/180-day horizons, 90-day half-life, 20-item digest cap) is a
   provisional placeholder, adopted as the shipped default only.
2. Before `[lifecycle].enabled` is ever set `true`: re-measure the waived
   evidence, confirm or replace every placeholder against the then-real
   corpus, and record it in `DECISIONS.md`. Enablement without that recheck
   violates the ratification decision.
3. Phase 8 amends zero stop lines; every prior stop-line bullet remains in
   force verbatim.

## Verification

M30's done-when is documents merged, suite and lint green, no source change.
The full offline `pytest -q`, `ruff check .`, and `ruff format --check .`
results are recorded in the M30 commit; no file under `harness/` or `tests/`
changed in this milestone.
