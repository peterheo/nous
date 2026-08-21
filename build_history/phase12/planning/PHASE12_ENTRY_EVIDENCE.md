# Phase 12 entry evidence — operator-directed waiver (2026-08-21)

The operator directed Phase 12 (Reflective Governance) to be implemented and the
`BUILD_SPEC_PHASE12.md` §0 entry gate bypassed. This memo records the measured
posture rather than relabeling missing evidence as satisfied. The matching
ratification is the `DECISIONS.md` entry of the same date; the spec's STATUS
block is deliberately left unamended.

| Gate item | Evidence | Disposition |
|---|---|---|
| 1. Prior suite and posture reports green; `RISKS.md` reviewed | Suite green; the three Phase 12 rows added to `RISKS.md` on this date are the review. | Satisfied. |
| 2. Clerical burden measured over the prior ≥ 30 days, plus one real instance of a trigger or review noticed late | `CLERICAL_BURDEN_LOG.md` started its clock **2026-08-21**, the same day as this waiver, and holds zero rows. The window cannot close before **2026-09-20**. No operator-hours are priced and no late notice is recorded. | Unsatisfied; waived. |
| 3. At least one Phase 4 §7 trigger has genuinely fired | None has ever fired in the project's history. The weaker claim the gate permits in its place is the honest one: the pipeline is built against a predicted burden, not an observed crossing. | Unsatisfied; waived. |
| 4. M46 governance record complete; operator re-ratification | This memo, the `DECISIONS.md` entry, the three `RISKS.md` rows, and the `CLAUDE.md` posture amendment. | Performed against the absent evidence. |

## What bounds the risk, since the gate does not

- **Zero stop-line amendments.** §0.2 is empty by design, and the spec states
  that a milestone appearing to need one is misdesigned. No existing behavior
  changes; nothing forbidden yesterday is permitted today.
- **No authority from model text.** A drafted memo is inert prose in the agent
  workspace. Only the operator moves content into the repository, by hand,
  outside the harness. Every draft carries `STATUS: MODEL DRAFT — NO AUTHORITY`.
- **Metrics stay infrastructure.** The generators compute every number from
  receipts and events; the model narrates numbers handed to it (§0.3) and
  computes none. Every number is mechanically checkable against its cited ids.
- **Dormant landing.** `[reflection].enabled = false`, zero shipped watch rows.
  Enabling the feature and creating the first watch are two further operator
  acts.
- **The §7 ledger is untouched in authority.** It becomes *watched*; every
  crossing still requires the full §7.1 protocol, human-executed, before code.
  This waiver is not a §7 activation.

## What continues, and what is still owed

The clerical-burden log keeps running — the measurement does not stop because
the gate was waived, and a trivial burden at the close of the window is evidence
against the phase, to be recorded as such.

Every numeric threshold in `BUILD_SPEC_PHASE12.md` remains a provisional
placeholder. Confirm-or-replace re-ratification against real clerical-burden
evidence is owed before `[reflection].enabled` is ever set true.

The declined alternative remains the current state: the operator doing all
clerical governance by hand, forever. It is fully workable, and the available
evidence favors it, since the burden it costs has not yet been priced. The
operator nevertheless chose to build the closed, dormant machinery now.
