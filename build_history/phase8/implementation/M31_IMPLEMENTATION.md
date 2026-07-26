# M31 — Validity schema and transitions

- **Date:** 2026-07-24
- **Spec:** `BUILD_SPEC_PHASE8.md` §5, §5.1, §6.1, §8 (M31)
- **Tests first:** `tests/m31/` (38 tests) were written before the source
  change, then the implementation was built to green them plus the full
  offline suite (502 passed) with clean `ruff check` / `ruff format`.

## What was built

- **Migration `0009_lifecycle.sql`.** Additive columns on `memories`:
  `validity_class` (durable|seasonal|volatile, default durable),
  `lifecycle_valid_until` (nullable), `lifecycle_status`
  (active|stale|archived, default active), `partition` (personal|work,
  default personal), plus a partial index on due horizons and the two
  contradiction tables from §5 (schema only — all digest machinery is M32).
  Name finalization against the real schema (§5 anticipated this):
  `valid_until` already belongs to the supersession contract and
  `expires_at` to retention expiry, so the lifecycle horizon is
  `lifecycle_valid_until`.
- **`[lifecycle]` config** (`LifecycleSettings`): all §4 fields, shipped
  dormant (`enabled = false`), every numeric a provisional placeholder per
  the M30 waiver.
- **Rules-first assignment** (`harness/memory/lifecycle.py`):
  deterministic patterns for explicit dates ("until 2026-08-15", "through
  March 2027") and duration phrases ("for the next 2 weeks") set class and
  horizon from the user's own words; only the ambiguous residue uses the
  model's enum, added as exactly one required field on the existing
  extraction schema when (and only when) the lifecycle is enabled; absent
  or invalid enums resolve to durable; a user-stated date always wins.
  With the lifecycle disabled the extraction schema, prompt, and messages
  are byte-identical to the pre-Phase-8 surface (asserted by test),
  preserving the established structured-output contract.
- **Sweep** (`lifecycle.sweep`, riding the existing job machinery): a
  `lifecycle_sweep` job is enqueued by `schedule_maintenance` only while
  enabled (deduplicated, ≥24 h apart) and handled by the idle-gated
  worker. Each transition is one transaction (status flip + `memory_expired`
  event with id/class-only payload) via `memories.set_lifecycle_status`;
  crash-seam tested (first row commits, failed row rolls back whole).
  Supersession-closed and tombstoned rows are excluded by the due query —
  expiry never reinterprets those contracts, and nothing is ever deleted.
- **Exclusion.** `select_injected` skips non-active rows (chat and agent
  retrieval both funnel through it); `list_core_eligible` excludes them
  from consolidation; `search_current` gains a `lifecycle_status` filter
  defaulting to active. Stale rows stay queryable via
  `GET /memory?lifecycle=stale|archived|all`.
- **Operator surface.** `POST /memory/{id}/lifecycle` (restore / stale /
  archive with audit events), `GET /lifecycle/report` (shape-only counts by
  class and status plus due-soon), and `harness/cli/lifecycle.py`
  (`report`, `stale-list`, `set-status`) following the ingest CLI pattern.

## Deviations recorded

1. `lifecycle_valid_until` column name (spec wrote `valid_until`; the real
   schema already uses that name for supersession closure — §5's "names
   final at build time" clause).
2. One event type beyond the §5 list: `memory_lifecycle_restored` for the
   operator's reversal, so restores are audited distinctly from stale
   flips.
3. The non-active exclusion filter is unconditional rather than gated on
   `[lifecycle].enabled`: rows can only leave `active` via the
   enabled-gated sweep or an explicit operator action, so the filter is
   provably inert while disabled (golden tests), and an operator's archive
   decision keeps holding if the switch is later turned off. §4's
   "ranking unchanged" refers to the M32 recency factor, which is strictly
   gated on the switch.
4. Contradiction tables land in 0009 with zero writers (one §5 migration
   rather than a second migration at M32).

## Verification

`pytest -q` full: 502 passed, 2 live deselected. `ruff check .` and
`ruff format --check .` clean. M31 acceptance evidence: migration
apply/rollback/idempotence on a copy of the production schema (staged
pre-0009 directory, poisoned-statement rollback), fake-LLM extraction flows,
per-row sweep transactionality, retrieval/context/core exclusion, operator
round trip, and the disabled-golden suite proving zero behavior change with
the switch off.
