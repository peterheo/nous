# MB7 — Task origination from the device (2026-08-09)

App-repo milestone, `nous-mobile` at `/root/nous-mobile`. Zero harness
changes: `POST /task` was already built and already companion-classed in
`harness/api/dependencies.py:COMPANION_ROUTES`, matching §5.1's normative
table. No new route, no new dependency, no config change.

**Why it was built.** Peter asked Nous about the weather from the phone and
was told it could not search. That answer was correct and the diagnosis is
worth keeping: `harness/router/rules.py:92-104` can only ever offer
`read_file` and `search_files`, and only when the message mentions a file or
path — which is exactly what `BUILD_SPEC.md:338` requires ("Tools are offered
only when the message references files/paths"). With no candidate tools,
`harness/api/routers/chat.py:250` injects `NO_TOOLS_CLAUSE`, which instructs
the model to say plainly that it cannot act. `web_search` is registered and
healthy — `harness/tools/external.py:74`, 71 `tool_completed` events, most
recent `2026-08-08T16:38:58` — but it is reachable only from the agent loop
(`harness/agent/plan.py:137`), i.e. from a durable task. The phone had no way
to create one, so the only path to a tool was unreachable from the device.

**What the system can now do.** Originate a durable agent task from the
phone, by composing a goal string.

**What must never happen.** A new origination path — this is the existing
operator/API path of design-doc v6 §3's closed threefold rule, reached from a
different client. A goal held on the device for later transmission. A budget,
deadline, plan, or confirmation decision made client-side. A partition sent
from a companion credential. Any widening of `COMPANION_ROUTES`.

**Recovery when it fails halfway.** A creation that never reached the harness
leaves nothing behind: no local record, no queue, no retry. The goal stays in
the composer with the reason shown and the human decides whether to ask again
(§6.6). The failure that remains possible is a response lost after the server
committed the task — the task exists and the phone reports failure. That is
accepted rather than solved: the alternative is a client-generated
idempotency key, which is the first half of the retry machinery §9 forbids.
The task list is the reconciliation surface, and a duplicate is cancellable.

## What was built

- `src/api/client.ts` — `createTask(goal, sessionId?)`, posting `{goal}` and
  `{goal, session_id}` and nothing else. Deliberately not idempotent, for the
  reason above.
- `app/new-task.tsx` — the compose screen, presented as a modal. Controlled
  input, disabled while in flight, `router.replace` to the created task's
  detail so Back lands on the list rather than on a filled form that would
  invite a second identical task.
- `app/(tabs)/tasks.tsx` — a header `+` following the ChatScreen precedent
  (`Stack.Screen options={{headerRight}}` from inside the tab screen).
- `app/_layout.tsx` — the route, `presentation: 'modal'`.

## Spec deviation recorded

§5.1's normative table classes `POST /task` companion-yes and §0's ground
rules state that "app task creation is the existing operator/API path of v6
§3's closed threefold rule" — a sentence that presupposes the app creates
tasks. §1's enumeration of the app nonetheless lists only "task
list/detail/cancel". §1 is treated as the incomplete text; §5.1 is the
normative table and governs. No stop line moves, and §0.2 is untouched.
Recorded in both `DECISIONS.md` files.

## Verification

App suite `16 suites / 103 tests` green, `npx tsc --noEmit` clean,
`eslint .` clean, `prettier --check .` clean. Five client tests and four
screen tests were written before the code and observed failing first.

Live, against the running harness over the phone's own path
(`https://peter-sys.tail8078de.ts.net/nous`, companion token):

- `POST /task` with `{"goal":""}` → **422** `task goal must not be empty`,
  raised by `harness/store/tasks.py:274`. This proves companion reach and
  server-side validation while creating nothing.
- `GET /memory` with the same token → **404**, confirming classing is still
  deny-by-default around the route being used.

Not yet done: no device build has run this screen. The MB5/MB6 physical
ceremonies remain open and this milestone adds one item to them — create a
task from the phone and watch it reach `web_search`.
