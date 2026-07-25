# M34 — Governance (no code)

- **Date:** 2026-07-25
- **Mode:** Operator-directed entry. Partial waiver: M35 proceeds under §0
  item 3's own re-arm clause; M36–M37 stay gated. Recorded as the M17 pattern
  in `DECISIONS.md` (2026-07-25 entry).

## What happened

The operator instructed that Phase 9 implementation begin immediately, one
day after `BUILD_SPEC_PHASE9.md` was ratified with its entry gate explicitly
closed and *not* waived. The gate was therefore measured before disposition
(`PHASE9_ENTRY_EVIDENCE.md`, same baseline), and the measurement changed the
answer: the phase splits cleanly into a part the spec already authorizes and
a part that is inert if built today.

## Gate disposition

| Gate item | State at ratification | Disposition |
|---|---|---|
| 1. Suite + posture green, risk review | Suite and lint green at this ceremony; PHASE2–8 posture reports historical PASS | Suite/lint satisfied fresh; posture regeneration waived, owed at the next version-update ceremony (unchanged from the Phase 8 disposition) |
| 2. ≥30 clean unattended scheduled fires | **0** — zero schedules, zero templates, zero fire events, all 74 tasks `origin=api` | **Not waived. Blocks M36.** |
| 3. ≥50 confirmed executions across ≥2 tools; correction rate recorded | 59 across 13 tools; correction rate never tracked | Count satisfied. Rate unmeasurable → §0 item 3's re-arm clause applies: **M35 builds the tracking**, M36's gate re-arms on 14 further days |
| 4. M34 record + re-ratification | This record | Performed against the measured memo |

## Why M35 proceeds and M36 does not

§0 item 3 is not silent about the missing-corrections case; it prescribes it:
*"if corrections were never tracked, M35 builds the tracking and the gate for
M36 re-arms on 14 more days of data."* Building M35 is therefore following
the spec, not waiving it. M35 also changes no behavior by its own acceptance
criteria (gateway golden-output comparison, switch on and off), so it spends
no safety margin.

M36 is the opposite on every axis. It needs a waiver of an explicit
calendar-based re-arm clause *and* of a gate item at literal zero, and the
measurement shows it would return nothing for that cost: the best
(tool, argument-shape) pair in production history has 2 clean executions over
0.1 days against a 30-over-14-days threshold, because real calendar and
search arguments are near-unique per call (7 executions / 7 distinct shapes
on `mcp.gcal.create_event`). A grant surface built today could not issue one
grant. Deferring M36 costs no capability; building it would spend the
architecture's central safety property for none.

## The design question this gate surfaced

Exact-shape grants (§6.1: no wildcards, every parameter exact/enum/bounded
range) may be structurally mismatched to this operator's tool mix. The memo
lays out the three options — lower `eligibility_min_clean` against measured
reality, amend §6.1 to bind a parameter subset with the rest range-bounded,
or accept that the first eligible pairs are low-variance status tools rather
than the calendar tools that motivated the phase — and takes none of them.
This is exactly the class of finding an entry gate exists to produce, and it
should be resolved before M36 is written rather than during it.

## Risk and ledger review

Every `RISKS.md` row was reviewed at this gate. The Phase 9–12
ratified-ahead-of-evidence row (2026-07-24) is reopened by this measurement
per its own revisit condition — its "if the measured evidence contradicts a
spec's premise" clause fired on the first phase tested, in the corrections
baseline and the shape-eligibility finding. The Phase 4 §7 sophistication
ledger was checked; no item triggered, and this phase is an owner-authority
adoption, not a §7 activation. Two new rows land with this milestone:
standing-grant blast radius carried at document level, and the shape-drafting
mismatch above.

## Artifacts

- `build_history/phase9/planning/PHASE9_ENTRY_EVIDENCE.md` — measurements
- `DECISIONS.md` 2026-07-25 entry — the recorded governance change
- `docs/project/RISKS.md` — two new rows
- `CLAUDE.md` — authority-order and workflow amendments
- `PROGRESS.md` — one paragraph

Done when: documents merged, suite green, no source change. Satisfied — this
milestone touched no file under `harness/`.
