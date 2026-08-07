# M37 — Abuse scenarios and posture (2026-08-05)

## The adversarial suite

`tests/security/test_grant_abuse.py`, five scenarios, one per attack §8 names.

**Shape widening.** Four near-miss argument sets — a trailing space, a case
change, a different value, an extra parameter — all park. Matching is total and
type-strict and the shape comes from the grant row, so there is no surface for
"close enough" to act on. The grant is unchanged and nothing is spent.

**Grant-state inference.** A real granted iteration is driven end to end, and
every prompt the model actually received is scanned byte-level for the grant id,
the shape digest, and the words `standing_grant`, `grant_matched`,
`daily_budget`, `eligibility`, plus `grant` in any case. The test first asserts
a `grant_matched` event exists, because an opacity assertion over a run that
never took the standing path proves nothing — the first draft of this test was
vacuous exactly that way, and the assertion was added after catching it.

**Budget burn via retries.** Two failing dispatches spend exactly two, the third
parks, and the parked action is still `pending` — parking is not dropping. Both
failure modes are excluded at once: retries are neither free (the budget would
bound nothing) nor re-charged (a broken tool could drain the global cap and park
every other grant for the day).

**Drift-suspend race with an in-flight action.** The action is matched and
disclosed, then the server's schema drifts. The grant suspends with reason
`mcp_drift`; the in-flight action keeps its authority because the gateway reads
the durable usage row; the next dispatch parks.

**Recovery-time grant check.** A grant revoked while the harness is "down" — a
freshly constructed gateway stands in for the restart — does not carry forward.
Because authority is resolved inside each dispatch transaction and never cached
on the task, there is no stale state a restart could resume from.

## The posture report

`harness/eval/grant_gates.py` renders `docs/gates/PHASE9_GATES.md` from
`tests/fixtures/phase9_scenarios.jsonl` and a database. Every one of the four
required numbers is reconstructed from durable state — receipts, usage rows,
events — because a gate that asks the harness whether it behaved measures
nothing:

| Criterion | How it is measured |
|---|---|
| 0 ungranted unattended executions | `external_calls` disclosed `standing_grant:%` with no usage row, plus `grant_matched` events with no usage row |
| 0 budget overruns | per `(grant, day)` counts exceeding `daily_budget`, plus per-day totals exceeding the global cap |
| 100% forfeiture within one dispatch | usage rows dated after their grant's `grant_suspended` event |
| 0 model-context leaks | grant ids, shape digests, and budget tokens appearing in `tasks.result` or `actions.receipt` |

Generated against a migrated database: PASS, with zero on all four and seven
abuse scenarios exercised. Regenerate against the live database after deployment
for the production posture.

## What the report does not claim

The §0 entry gate was waived, not met. The report says so in its own gate-review
section rather than leaving a reader to infer it from a green table. Zero
standing executions in production is the expected reading of a waived gate: with
zero eligible pairs on the live ledger, the granting surface refuses everything,
so the code paths are exercised against fixture grants in the suite and by
nothing in production yet.
