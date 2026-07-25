# Phase 9 Entry Evidence — Measured at Operator-Directed Entry

- **Measured:** 2026-07-25T02:43:39Z
- **Baseline:** `3097489bc4652541615bb0e2bee09422ab67e010`
- **Source:** read-only SQL against the production SQLite database in the
  running `nous` container (`/data/harness.db`), copied to a scratch file.
- **Status:** ACCEPTED as the evidence of record for the M34 disposition.
- **Authority:** `docs/specs/BUILD_SPEC_PHASE9.md` §0. This memo does not
  waive a gate item; it measures them so the operator's disposition is
  recorded against fact rather than assumption.

## Entry-gate measurements

| §0 gate item | Requirement | Measurement | Verdict |
|---|---|---:|---|
| 1 | Prior suite + posture reports green; `RISKS.md` reviewed | Suite/lint re-run at this gate; PHASE2–8 gate reports present as historical PASS records | PARTIAL — see below |
| 2 | ≥ 30 clean unattended scheduled fires, zero attributed incidents | **0** | **UNMET (0/30)** |
| 3 | ≥ 50 confirmed external executions across ≥ 2 distinct tools, operator correction rate recorded | 59 confirmed across 13 tools; **correction rate never tracked** | COUNT MET; rate UNMEASURABLE |
| 4 | M34 governance record complete, operator re-ratification | This entry | PERFORMED against this memo |

## Item 2 — the calendar-time gate is at zero, not merely short

Phase 6 is built and posture-verified offline, but has never originated a
task in production. The store holds:

| Fact | Count |
|---|---:|
| `schedules` rows | **0** |
| `task_templates` rows | **0** |
| Schedule/fire events of any type | **0** |
| Tasks by origin | 74, **all** `api` |

This is the gate design v7 §9.3 wrote as the sole precondition for exactly
the amendment Phase 9 makes — letting a scheduled task execute unattended.
Its numerator is zero. Unlike Phase 8's item 2 (a "not enough corpus yet"
gap at 15/100), this is a "never happened at all" gap: no unattended
execution has ever occurred on this deployment, so there is no operational
experience of scheduled origination to generalize from.

## Item 3 — count met, correction rate structurally unmeasurable

Confirmed, completed, confirmation-gated executions total 59 across 13
distinct tools (terminal gated executions: 59, all 59 carrying
`confirmed_at`, consistent with the 2026-07-22 ledger recheck). The count
threshold and the two-tool threshold are both met.

The **correction rate is not measurable at all**: no corrections table, no
undo/edit/flag signal, and no event type records an operator correcting a
completed action. The 4 `memory_deleted`/tombstone rows are memory
deletions, not action corrections. §0 item 3 anticipates precisely this
state and routes it: *"if corrections were never tracked, M35 builds the
tracking and the gate for M36 re-arms on 14 more days of data."*

## The finding that matters most: exact shapes are near-unique in practice

§6.1 binds a grant to a (tool, **argument-shape**) pair with no wildcards,
and §6.2 requires ≥ `eligibility_min_clean` (30) clean executions **of that
pair** over ≥ 14 days. Grouping the confirmed corpus by tool *and* distinct
`arguments_hash`:

| Tool | Confirmed executions | Distinct argument shapes | Best single-shape count | Day span |
|---|---:|---:|---:|---:|
| `mcp.gcal.create_event` | 7 | 7 | 1 | 3.9 |
| `mcp.gcal.list_events` | 6 | 6 | 1 | 1.1 |
| `mcp.exa.get_contents` | 6 | 4 | ~2 | 3.1 |
| `create_reminder` | 5 | 5 | 1 | 0.3 |
| `mcp.exa.search` | 3 | 3 | 1 | 3.1 |
| `mcp.nous-status.disk_usage` | 2 | 1 | **2** | 0.1 |
| `mcp.nous-status.data_store_status` | 2 | 1 | **2** | 0.1 |
| `mcp.nous-status.backup_status` | 2 | 1 | **2** | 0.1 |

The best (tool, shape) pair in the entire production history has **2 clean
executions over 0.1 days**, against a threshold of 30 over 14 days — 6.7% of
the count on 0.7% of the span. The cause is visible in the shape column:
real calendar and search arguments carry per-call dates, ids, and queries,
so nearly every execution is its own shape.

**Consequence for M36.** A grant surface built today could not issue a single
grant: no pair can be eligible, and none is on a trajectory to become
eligible under the current threshold. M36 built now would be inert by
construction — it would spend the architecture's central safety property and
return zero capability.

**Consequence for the spec.** This is a design question the entry gate was
supposed to surface, and it did: exact-shape grants may be a poor fit for
this operator's actual tool mix. Options for the operator, none of which this
memo takes: lower `eligibility_min_clean` against measured reality; define
shapes over a *subset* of parameters with the remainder bounded by range or
enum (a §6.1 amendment, and a real widening of blast radius); or accept that
the first eligible pairs will be low-variance status tools
(`mcp.nous-status.*`) rather than the calendar tools that motivated the
phase. Resolving this belongs in M36's re-armed gate, with the corrections
data M35 produces.

## Item 1 — posture disposition

The full offline suite and repository-wide lint are re-run green at this
ceremony. `PHASE2_GATES.md` through `PHASE8_GATES.md` are present as
historical PASS records; PHASE8's was generated 2026-07-24. As at the Phase 8
ratification, they are accepted as historical rather than freshly
regenerated, with regeneration owed at the next version-update ceremony.
`RISKS.md` was reviewed in full at this gate; the Phase 9–12
ratified-ahead-of-evidence row (2026-07-24) is the row this phase directly
tests, and it is reopened here by measurement rather than by argument.

## Recommendation

1. **M34 and M35 proceed.** M35 is authorized by §0 item 3's own re-arm
   clause without any waiver: corrections were never tracked, so M35 builds
   the tracking. M35 changes no gateway behavior by its own acceptance
   criteria.
2. **M36 and M37 do not proceed today.** They require overriding an explicit,
   non-placeholder, calendar-based re-arm clause (14 days) *and* a gate item
   sitting at literal zero, and would produce inert code regardless. The
   earliest the M36 gate can re-arm on corrections data is **2026-08-08**
   (14 days from M35 landing), and item 2 cannot re-arm until scheduled
   origination is enabled in production and accumulates 30 clean fires.
3. **The shape-eligibility finding above should be resolved before M36 is
   written**, not during it.
