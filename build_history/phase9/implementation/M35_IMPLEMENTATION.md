# M35 — Corrections capture and the trust ledger

- **Date:** 2026-07-25
- **Scope:** evidence only. No gateway change, no grant rows, no behavior
  change with the switch in either position.
- **Authority:** `BUILD_SPEC_PHASE9.md` §1.1–§1.2, §5, §6.2; entered under the
  §0 item 3 re-arm clause per the M34 disposition (DECISIONS.md 2026-07-25).

## What was built

Tests first (52 acceptance tests in `tests/m35/`), then:

| Component | Purpose |
|---|---|
| `harness/store/migrations/0012_grants.sql` | `corrections` (written) and `standing_grants` (zero writers, M36) |
| `harness/grants/shapes.py` | §6.1 exact/enum/bounded-range shapes, total matching, stable digest |
| `harness/grants/ledger.py` | §6.2 evidence computed from receipts joined to corrections at read time |
| `harness/store/grants.py` | append-only correction rows + `correction_recorded` event, one transaction |
| `harness/cli/grants.py` | `report`, `correct` — operator surface only |
| `/grants/eligibility`, `/grants/corrections` | same, over the API; 403 on tool-execution context |
| `[grants]` in `config.py` and `config.toml` | §4 placeholders, dormant |

## Notable choices

**Corrections are append-only.** There is no `delete_correction` or
`update_correction`, and a test asserts their absence. The ledger's honesty
depends on the evidence not being revisable after the fact; an operator who
mis-files a correction re-earns the window rather than editing history.

**The reset point is the correction's recording time, not the corrected
action's timestamp.** §6.6 says a correction "resets its evidence" and that
reinstatement needs "fresh eligibility over a fresh window"; it does not say
where the window opens. Both readings are defensible and the stricter one was
taken: confirmations given *before* a fault was discovered are not
retroactively trustworthy, so everything up to the discovery is discarded.
This is an implementation decision on a point the spec left open, recorded
here rather than in `DECISIONS.md` because it deviates from nothing.

**`eligibility_max_corrections` is enforced against the surviving window,**
where it is zero by construction. The check is kept rather than dropped so a
future change to the reset rule cannot silently widen eligibility.

**Only confirmation-gated, completed, confirmed actions are evidence.** An
ungated call proves nothing about *earned confirmation*, and a gated call
without `confirmed_at` never passed the gate this phase would relax. Failed,
cancelled, and pending actions are excluded.

**`standing_grants` lands with no writer.** §5 is one migration, so the table
ships now and stays empty — the same choice recorded for the Phase 8 digest
tables at M31 (DECISIONS.md 2026-07-24, deviation 4). `list_grants` exists as
a read path so tests can assert emptiness; nothing can create a row.

## How it was verified

- `tests/m35/test_shapes.py` — §6.1: wildcards, regexes, empty enums,
  half-open ranges, and bare values are all refused; matching is total and
  type-strict (`5` never matches `"5"`, `True` never matches a range).
- `tests/m35/test_ledger.py` — every count hand-computed in the test.
  Includes the reset window re-earning after a correction, no trust transfer
  across tools or shapes, and `test_shipped_placeholder_thresholds_qualify_
  nothing_yet`: 28 executions of near-unique shapes qualify nothing at the
  30/14 defaults, the M34 finding encoded as a regression test.
- `tests/m35/test_corrections.py` — all four kinds round-trip attributed to
  their action; row and event commit together; payloads carry ids and the
  tool, never argument values; unknown kinds and unknown actions are refused.
- `tests/m35/test_eligibility_report.py` — the report lists exactly the
  qualifying pairs, never carries argument values, emits no grant event, and
  returns 403 to a tool-execution context on both routes.
- `tests/m35/test_gateway_unchanged.py` — the milestone's core claim: the
  gateway source contains no reference to grants, standing paths, ledgers, or
  eligibility; it does not import `harness.grants`; every external-mutation
  tool still carries `confirmation_policy: "always"`; no grant rows ship.
- Full offline suite: **610 passed**, 2 deselected. `ruff check .` and
  `ruff format --check .` clean. `tests/m1/test_store.py` updated for
  migration 12.

## What was deliberately not built

M36's grant creation, shape matching in dispatch, budgets, and forfeiture;
M37's abuse suite and `PHASE9_GATES.md`. Both remain gated — see
`M34_GOVERNANCE.md` and the `RISKS.md` rows. The `[grants].enabled` switch
exists so M36 has something to gate; in M35 it is inert, and a test asserts
that flipping it changes nothing.
