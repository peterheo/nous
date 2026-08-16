# The fix list — implementation record (2026-08-16)

Non-phase interface work. Authorized by `DECISIONS.md` 2026-08-16 and the sixth
`BUILD_SPEC_MOBILE.md` §0.2 amendment of the same date.

## What was built

| Piece | Where |
|---|---|
| `feedback` table | `harness/store/migrations/0022_feedback.sql` |
| Store module | `harness/store/feedback.py` |
| Composable correction writer | `harness/store/grants.py:record_correction_in_transaction` |
| Routes | `harness/api/routers/feedback.py`, registered in `api/app.py` |
| Request models | `harness/api/models.py` (`FeedbackCreate`, `FeedbackResolve`) |
| Companion classing | `api/dependencies.py:COMPANION_ROUTES` + `tests/security/test_companion_scope.py` |
| Chat REPL `/wrong`, `/help` | `harness/cli/chat.py` |
| Task shell `/wrong` | `harness/cli/agent_ui.py` |
| Operator CLI | `harness/cli/feedback.py` |
| App client + sheet | `nous-mobile` `src/api/client.ts`, `src/components/FeedbackSheet.tsx`, `TurnView.tsx`, `app/(tabs)/index.tsx`, `app/task/[id].tsx` |

## The decision that shaped it

`corrections` already existed and was the obvious place to put this. It could
not hold it, for three separate reasons, and the third is the one that matters:

1. `corrections.action_id` is a hard FK to `actions`, so a chat turn — the case
   most in need of marking — has no handle.
2. No note, no status. It records that something was wrong, never what to fix,
   and nothing reads it back as a list.
3. It forfeits. `store/grants.py:135-151` suspends any standing grant the
   action ran under, in the same transaction, and `grants/ledger.py:63-124`
   recomputes eligibility from those rows at read time. Filing a dev note would
   have subtracted trust from a tool that behaved correctly.

Extending it in place was declined on (3): a feedback loop only closes if
filing is cheap, and filing cannot be cheap if it silently revokes authority.

## Boundaries asserted by test, not by construction

- **The device files, never forfeits.** `POST /feedback` is the only
  companion-classed route; list, resolve, and escalate are operator-only.
  Verified live: 200 to file, 404 to the other three, byte-identical to a
  nonexistent route.
- **Feedback never reaches the model.**
  `tests/integration/test_feedback_flow.py` files a note with a distinctive
  token and asserts its absence from every message the fake model received on
  the next turn.
- **The note is a secrets sink.** Rejected at the API boundary with a
  `secret_rejected` event and no row.
- **Row and audit event are one transaction.** Falsified before it was trusted:
  a deliberate `connection.commit()` between the insert and the event made
  `tests/store/test_feedback.py` fail on the orphaned row.

## Deviation from the plan

The plan listed a `tests/observability/test_audit_completeness.py` entry for
`feedback_recorded` / `feedback_resolved`. Not done, deliberately:
`correction_recorded` — the closest analogue, and spec-mandated — is not in
that required-events list either, and `tests/CLAUDE.md` puts audit assertions
where the event is caused. Both events are asserted in `tests/store/`.

## Gates

- Full offline suite: 699 passed, 10 live deselected.
- `ruff check .` and `ruff format --check .` clean across 226 files.
- `nous-mobile`: 110 tests, `tsc --noEmit` and `eslint` clean.
- Live, scratch database: add / list / export / resolve through the real CLI
  against a real uvicorn instance; escalation of a turn refused with its
  reason; companion boundary as above.

## Owed

- Production redeploy. The image builds from the working tree, which also
  carries unrelated in-flight Gmail bridge work, so the deploy is the
  operator's call rather than a step taken here.
- A device ceremony for the app half, alongside the ones MB5 and MB8 already
  owe.
