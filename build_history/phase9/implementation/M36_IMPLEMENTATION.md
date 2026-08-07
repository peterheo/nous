# M36 — Grants, the standing path, and forfeiture (2026-08-05)

Built under a waived §0 entry gate by operator direction; the governance record
is the `DECISIONS.md` entry of the same date, and the spec's status block
carries the same text. Items 2 and 3 of the gate were unsatisfied and are not
marked otherwise anywhere.

## What was built

**Migration 0017 — `grant_usage`.** One row per standing execution, keyed by
`action_id`, carrying `grant_id`, the UTC `day`, and `created_at`. This is the
budget ledger and the audit link from an action back to the authority that let
it run.

**`harness/store/grants.py`** gained the writer the table shipped without in
M35: `create_grant`, `get_grant`, `list_grants(status=…)`, `suspend_grant`,
`revoke_grant`, `reinstate_grant`, `suspend_for_tool`, `suspend_for_server`,
`usage_for_action`, `standing_usage`, and the `StandingPath` hooks.

**`harness/grants/granting.py`** (new) holds the §6.3 refusals: unregistered
tool, un-acked MCP snapshot, outbound third-party communication by data
category, unbounded shape, and the pair not being eligible. The spec's §3
layout names only `ledger.py` and `shapes.py` under `harness/grants/`; this
third module is an addition, not a substitution, and it exists because the
refusals need the registry and the ledger together — neither of which the store
layer should import.

**`harness/store/tasks.py`** — `dispatch_action` takes an optional
`standing_grant` conforming to a structurally-declared `StandingGrantPath`
protocol, so the task store keeps no dependency on grant machinery.
`_bind_disclosure` was extracted while doing this; it binds a
`confirmation` disclosure to either the action id or the grant id.

**`harness/tools/gateway.py`** — builds the standing path when
`[grants].enabled`, and `_admit` accepts a grant-backed external action through
`_grant_backed`, which reads the durable usage row.

**`harness/api/routers/operator.py` and `harness/cli/grants.py`** — `GET
/grants`, `POST /grants`, `POST /grants/{id}/revoke`, `POST
/grants/{id}/reinstate`, with `list` / `grant` / `revoke` / `reinstate`
subcommands. All operator-context-only, like every route beside them.

## Three decisions worth the ink

**The budget is counted, not decremented.** `COUNT(*)` over `grant_usage` for
the UTC day *is* the spend. There is no stored counter, so there is nothing to
drift, nothing to compensate after a crash, and no window in which a decrement
has landed and its action has not. "Exactly once" stops being a discipline and
becomes a primary key.

**The standing path can only remove a confirmation.** `resolve` is consulted
only when `requires_confirmation` is already true, and its single effect is to
clear it. A non-match, a suspended grant, and an exhausted budget therefore all
produce the *same* action the system would have produced without Phase 9 —
which is why §6.5's "a parked action reads identically" needed no special
handling, and why `[grants].enabled = false` restores Phase 6 behavior by
leaving a hook absent rather than by taking a different branch.

**Authority is resolved once, at dispatch, and read back thereafter.** The
gateway does not re-decide; it asks whether a usage row exists. Re-deciding
would let a grant suspended between dispatch and execution retroactively
un-authorize an action already disclosed, which §5.1 explicitly forbids, and —
worse — would let a grant *reinstated* in that window admit a call the dispatch
transaction had refused.

## Forfeiture

All five §6.6 triggers, each atomic with whatever discovered it:

| Trigger | Where it fires | `suspended_reason` |
|---|---|---|
| Correction on a matched action | `record_correction`'s transaction | `correction` |
| Operator revoke | `revoke_grant` | (status `revoked`) |
| MCP drift | `apply_discovery`'s drift branch | `mcp_drift` |
| Server disable or removal | `set_enabled(false)`, `remove_server` | `server_disabled` |
| Three consecutive tool failures | `StandingPath.resolve` | `consecutive_failures` |

The last is evaluated at resolve time inside the dispatch transaction rather
than on completion, which is what makes M37's "forfeiture latency ≤ one
dispatch" exact rather than approximate: the first call after the third failure
is the one that parks.

Drift suspends whether or not a policy override existed, which extends Phase 5
§6.6 rather than reusing its condition — the grant was earned against a tool
that no longer presents the same contract, and that is true regardless of
whether anyone had relaxed a policy on it.

## Acceptance

`tests/store/test_standing_grants.py`, 12 tests, written red first: creation and
its refusals with crash rollback, the matching dispatch and its usage row and
event, five classes of non-match, suspended and revoked grants matching nothing,
per-grant and global budgets parking at the boundary, a crashed dispatch
consuming no budget, correction forfeiture, consecutive-failure forfeiture, and
the suspend/reinstate/revoke transitions. Full offline suite 556 passed, ruff
check and format clean.
