# MB4 — Tasks and confirmations (2026-08-08)

App-repo milestone, `nous-mobile` at `/root/nous-mobile`. Zero harness
changes: every route MB4 uses was already built and already companion-classed
in `harness/api/dependencies.py:COMPANION_ROUTES`. MB5 (voice, hardening,
live ceremony) is not started.

**What the system can now do.** Show the tasks the harness is running, and
approve or refuse a parked external action from the phone — the thing that
previously waited until Peter was at a terminal.

**What must never happen.** A confirmation composed from anything the model
wrote; a confirm sent without a fresh fetch and a face; a confirm that
survives being queued while offline; a stale screen approving an action that
is no longer the one it disclosed.

## The disclosure is composed, never rendered from prose

`src/tasks/disclosure.ts` builds the description from durable rows only — the
`actions` row and its `external_calls` row (`tool_id`, `provider`, `host`,
`data_categories`, `opt_in_source`), the same fields
`harness/cli/agent_ui.py:_handle_waiting` uses. There is no stored disclosure
prose to render, which is the point: §5.3's rule is structural rather than a
discipline the UI has to keep.

Three shapes, matching what the CLI distinguishes:

- **external** — the five `external_calls` fields.
- **overwrite** — an action with no external row but a `path` argument: file,
  and existing → new byte counts. Prior size is measured from `prior_state`
  without decoding it (base64 length arithmetic), because the app has no
  reason to hold a file's previous contents in memory to say how big they
  were.
- **opaque** — neither. The screen says it cannot describe the action and
  points at the terminal, rather than showing a bare confirm button. A
  confirmation surface whose worst case is an unexplained button is not a
  confirmation surface.

`pendingConfirmation` mirrors `tasks.py:confirm_action` clause for clause —
task `waiting_for_user`, `pending_action_id` matching, action `pending`,
`requires_confirmation` — so the app never offers a confirm the server will
409. Offering one trains the operator to tap through errors, which is the
opposite of what the gate is for.

## The confirm act, and why it takes a task id

`src/tasks/confirm.ts` is the whole sequence, kept out of the screen so its
order is testable: **fresh fetch → biometric → send**, or nothing.

It takes a *task* id, never an action id. A screen open for ten minutes cannot
confirm the action it happens to be rendering; the function re-fetches and
confirms whatever the server is parked on now, or returns `stale` and sends
nothing. The server's re-derivation of `arguments_hash` and the disclosure
hash inside the confirm transaction would have caught a superseded action
anyway — but that backstop should not be the only thing standing between a
stale screen and a wrong external write.

Fetching before prompting also means a task that already resolved costs no
Face ID prompt.

The confirm body carries `action_id` alone. The app sends no binding fields
and runs no client-side binding check (§5.3): the server's re-derivation is
the only check that decides, and a second one here would be the device
echoing back what the server just told it.

## Decline

There is no decline endpoint, and none was invented. The CLI offers three
things at a confirmation prompt — approve, leave it waiting, cancel the task —
and the app offers the same three: confirm, walk away (no call, task stays
parked), or `POST /task/{id}/cancel` behind a two-tap alert. Decline paths
take no biometric, per §6.3.

## Rendering

Every string the app did not compose renders with `dataDetectorType="none"` —
goals, results, plan steps, and every disclosure field. A hostname is exactly
what iOS will turn into a tappable link on sight, and a disclosure whose host
opens a browser is a disclosure that can launch something. No markdown, no
linkification, no auto-loading (§6.4).

## Scope held, and recorded in the app's `DECISIONS.md`

- **No reply path.** `waiting_for_user` covers questions as well as
  confirmations; `awaitingAnswer` tells them apart so a task parked on a
  question never renders as idle, and the screen says answering happens at
  the terminal. `POST /task/{id}/reply` is named in no milestone.
- **No task creation.** Companion-classed and would work, but MB4 stops at
  list/detail/cancel and `DESIGN_MOBILE_APP.md` §8 Q5 — biometric for
  creation? — is unanswered. Building it answers an open question by
  implication.

## Verification

`npx jest` 53 passed / 7 suites, `npx tsc --noEmit` clean, `npx eslint .`
clean, `npx prettier --check .` clean.

Written before the code and made to fail first: disclosure composition (every
refusal clause, both byte-counting paths, multi-byte UTF-8, the opaque
fallback, and a direct test that model prose in `task.result` reaches no
disclosure field), the confirm ordering (`['fetch', 'biometric', 'confirm']`,
no prompt when stale, no send when biometrics fail, server refusal
propagated), the client contract (`{action_id}` and nothing else, 409
surfaced intact, no retry), and the rendered disclosure (every field present,
`dataDetectorType` none on each).

Not covered offline, and owed to MB5's ceremony: the physical-device run —
network disabled mid-flow, a real parked action confirmed with Face ID and
one declined, and the untrusted-content rendering checked on a real screen.
The §6.6 offline paths are implemented and unit-covered at the client layer,
but "verified with the network disabled mid-flow" is a device test.
