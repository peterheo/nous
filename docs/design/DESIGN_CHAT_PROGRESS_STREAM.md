# Design: Chat Progress Stream — SSE on `POST /chat`

**Status: RATIFIED 2026-08-15** (`DECISIONS.md`), built as **MB8** spanning
both codebases. `BUILD_SPEC_MOBILE.md` §0.2 item 5 and §1 now carry it, its §9
SSE line has been replaced by the four lines in §9 below, and `BUILD_SPEC.md`
§6.1 step 7 carries the harness amendment. §11's four open questions are closed
in that entry; the answers are folded into §11 here. Two numbers in §1 were
re-measured at ratification and are corrected in place.

This is the design note
`BUILD_SPEC_MOBILE.md` §1 (line 120) named when it deferred "SSE streaming for
`/chat`" to v1.1 "— it touches the §5.1 turn-commit contract's visibility
edge", and which §9 (line 628) holds shut. Nothing here may be built until a
`DECISIONS.md` ratification entry exists and the spec lines in §10 have moved.

A rationale document cannot carry a MUST — the lesson `DESIGN_VOICE_IO.md` §0
records. The normative text this note proposes is quoted as such in §9 and
§10, marked for `BUILD_SPEC.md` §6.1 and `BUILD_SPEC_MOBILE.md` §9; everything
else here is reasoning and loses every conflict with those specs.

Companion documents: `DESIGN_MOBILE_APP.md` (the app that consumes this) and
the 2026-08-10 `BUILD_SPEC.md` §6.1 inline-wait amendment (the behavior that
made the silence long enough to notice).

## 1. Goal

Ask nous for the weather and watch it work, instead of watching nothing.

Today the operator types a question and the terminal stops. `cli/chat.py:53`
is a single blocking `client.post("/chat")` with no output between the prompt
and `assistant> …` on line 62. On the phone it is the same silence with a
spinner over it: `Composer.tsx:250` renders a bare `ActivityIndicator` while
`ChatScreen`'s `sending` flag is set (`app/(tabs)/index.tsx:33`).

The silence has a floor and it is long. A turn that originates a task appends
`chat_task_originated` at `api/routers/chat.py:541` and then calls `_await_task`
(`chat.py:550`, defined at `chat.py:269`), which polls the task row every
0.25 s for up to `[chat].inline_task_wait_s` — **45 s** in `config.toml:95`.
Re-measured at ratification across all 24 chat-originated tasks: **median 39.0 s,
and only 62% settle inside that ceiling** — so more than a third of these turns
already fall through to the "still running, ask again" fallback, with a tail to
211 s. (The note originally cited `DECISIONS.md` 2026-08-10's single ~42 s
sample.) The 2026-08-15 planning and denial repairs cut the weather goal to
~28–33 s and change none of this. So on nearly every weather-shaped question the
interface is mute for most of a minute, and the harness knew within two seconds
that a task named *what's the weather in Seoul?* had reached `planning`.

The information exists, is durable, and is already companion-readable through
`GET /task/{task_id}` (`api/routers/tasks.py:62`). What is missing is a way for
it to reach the client *during* the turn rather than after it.

What a fix must produce:

```
you> what's the weather in Seoul?
  ⠋ thinking… 2s
  ⠙ started a task: "what's the weather in Seoul?" — planning  8s
  ⠹ step 2/3: fetch current conditions · web_search  19s
assistant> It's 27°C and humid in Seoul right now…
```

## 2. What the deferral was protecting

The §1 deferral names the reason in a clause: SSE "touches the §5.1
turn-commit contract's visibility edge." That clause is correct and worth
stating in full, because the whole proposal below is shaped by it.

`BUILD_SPEC.md` §5.1 makes the turn commit one transaction: user turn,
assistant turn, the `sessions` version bump, the `turn_committed` event, and
the `extract` job enqueue — `store/sessions.py:321`, all inside the
`transaction()` at `:336`. The commit is conditional on the version the turn
observed (`:372` raises `VersionConflict` when the `UPDATE … AND version = ?`
matches no row), and the router turns that into a 409 and a 500 for any other
storage failure (`api/routers/chat.py:587`, `:595`).

The property that buys is exact: **an assistant reply is visible to a client
if and only if it is durable.** Today the reply reaches the wire at
`chat.py:610`, after the commit returned. If the commit raises, the client gets
a 409 or a 500 and has never seen a word of the reply — which is what makes
"retry the whole load/retrieve/generate/commit operation" a safe instruction
(`store/sessions.py:431`) rather than a way to show the operator two different
answers to one question.

Streaming *generated tokens* breaks that biconditional. Text on the screen
before the transaction commits is text that a `VersionConflict` can strand:
the user has read an answer that no session transcript contains, that no
`extract` job will ever see, and that the next turn's `[recent turns]` block
will not carry. The turn silently becomes two different histories, one on the
screen and one in the database.

That is a real hazard and it is the correct reason to have deferred. It is
also **not** a hazard of streaming as such. It is a hazard of streaming *the
reply*.

## 3. The split that makes this tractable

Two different things have been travelling under one word.

- **A progress stream** carries what the harness is *doing*: a task was
  originated, its status moved to `running`, it is on step 2 of 3, it is
  calling `web_search`. Every one of these is a durable row that already
  exists before the turn commits, and none of them is the assistant's reply.
- **A token stream** carries the reply itself, incrementally, as the model
  generates it.

Only the second crosses the visibility edge. The first can be delivered with
the biconditional of §2 fully intact, because the reply still appears exactly
once, atomically, after `commit_turn` returns — the client just receives it as
the last frame of a stream instead of as a response body.

**This note proposes the progress stream and only the progress stream.** Token
streaming stays deferred, with no date attached, and §9 keeps a stop line for
it. That is not a staging trick to get a foot in the door: the UX problem in
§1 is a 45-second silence about *task* work, and token-level rendering of a
reply that takes two seconds to generate would not have fixed it.

## 4. Proposal

### 4.1 Transport: content negotiation on the existing route

`POST /chat` with `Accept: text/event-stream` answers `text/event-stream`.
Every other `Accept` answers exactly what it answers today, byte for byte.

No new route. This is the governance-cheapest shape available: §5.1's scope
table (`BUILD_SPEC_MOBILE.md` §5.1) classes routes, and `COMPANION_ROUTES`
(`api/dependencies.py:27`) is a frozenset of `(method, path)` pairs. A new
`/chat/stream` would be a new row in the table, a new entry in that set, and a
new thing for the deny-by-default classing test to prove. Content negotiation
adds none of those: the companion token reaches `("POST", "/chat")` and that
is unchanged.

**Not `EventSource`.** The browser `EventSource` API cannot send a POST body
or an `Authorization` header, and it *auto-reconnects on stream drop* — which
here would re-POST the turn and commit it twice. We use the SSE wire format
over an ordinary POST, consumed by an HTTP client that does not reconnect on
its own. This is the same shape the Anthropic and OpenAI APIs use, and for the
same reason.

**Heartbeat.** A `: keep-alive` comment line every 15 s. The app talks to the
harness over tailscale, and a 45 s response with no bytes in it is what an
idle-timeout in any intermediary exists to kill.

### 4.2 Event grammar

Named events, JSON payloads, one per `data:` line.

```
event: accepted
data: {"session_id":"ses_…","trace_id":"tr_…"}

event: task
data: {"task_id":"tsk_…","goal":"what's the weather in Seoul?","status":"planning"}

event: task
data: {"task_id":"tsk_…","status":"waiting_for_tool","step":{"seq":2,"of":3,
       "description":"fetch current conditions"},"tool_id":"web_search"}

event: tool
data: {"tool_id":"read_file","round":1}

event: turn
data: {"session_id":"ses_…","turn_id":"trn_…","response":"It's 27°C…",
       "trace_id":"tr_…","task":{"task_id":"tsk_…","goal":"…"}}
```

Four rules give the grammar its whole safety argument:

1. **`accepted` is always first**, and carries the session id. The client
   knows its session before the turn ends — which incidentally fixes a real
   problem for the CLI, where `session_id` is `null` on turn 1
   (`api/routers/chat.py:406`) and there is currently nothing to correlate
   against.
2. **Exactly one terminal event, always last: `turn` or `error`.** A stream
   that ends without one is a failure the client reports as such.
3. **`turn`'s payload is byte-identical to today's `ChatResponse`**, and is
   emitted only after `commit_turn` returns. `error`'s payload is byte-identical
   to today's 409 and 500 JSON bodies, with the status code as a field. Both
   clients keep exactly one response model and one set of failure branches.
4. **`task` and `tool` events carry identifiers and durable status only** —
   never tool output, never model reply text, never memory content. Their
   fields are: the task id, the goal (which is the user's own message
   verbatim, per the 2026-08-09 no-goal-field rule), the status from
   `LEGAL_TRANSITIONS`, the plan step, and the registry tool id.

On rule 4 and disclosure: the plan step `description` is model-authored prose,
and it is already rendered to companion clients today — `GET /task/{id}`
returns `steps` (`store/tasks.py:2473`) and the app prints
`step.description` at `nous-mobile/app/task/[id].tsx:186`. So the progress
stream discloses nothing to a companion token that a companion token cannot
already fetch. It is a push of existing readable state, not a new window.

### 4.3 What changes in the harness

**The route.** `chat()` becomes a thin negotiator: on
`Accept: text/event-stream` it returns a `StreamingResponse` whose generator
runs the pipeline that the handler body runs today, emitting as it goes. The
pipeline itself is not duplicated — one function, one commit site, with an
optional emitter callback that is a no-op on the JSON path. A second copy of
the turn pipeline is exactly the parallel path the house rules forbid, and it
would drift from the commit contract within one milestone.

**The progress source.** `_await_task` (`chat.py:269`) already polls the task
row every 0.25 s. It gains an `on_change` callback and calls it when `status`,
the current step, or the pending tool id differs from the last emission. It
still does not drive iterations — the 2026-08-10 amendment's prohibition is
untouched, and the reason it gives (the worker's `agent_step` branch owns
schedule surfacing, initiative surfacing, job failure, and dead-job cleanup)
is unchanged by watching a row more attentively.

**The idle-gate accounting, which this change breaks and must repair.**
`track_chat_activity` (`api/app.py:174`) calls `chat_started()`, awaits
`call_next`, and calls `chat_finished()` in a `finally` at `:182`. With a
`StreamingResponse`, `call_next` returns when the response *starts* — before a
single byte of the body generator has run. Every streamed turn would therefore
execute with the chat marked inactive, and `can_run_p1`/`can_run_p2`
(`jobs/worker.py:54`, `:49`) would let background work run against an
interactive turn for the turn's entire life. This is not a pre-existing bug —
the middleware is correct today because no route streams — it is a hole this
change opens, and the fix belongs in the same milestone: the middleware wraps
`response.body_iterator` so the accounting spans the generator, keeping one
accounting site rather than adding a second for streaming.

Note that `_await_task`'s existing `yielded_to_background()` (`chat.py:288`)
must keep working through this: the turn still deliberately releases the gate
while blocked on the task, and still reclaims it to generate the final reply.

**No new dependency.** `StreamingResponse` is Starlette, already under
fastapi.

### 4.4 What changes in the CLI

`cli/chat.py` sends `Accept: text/event-stream` and reads with
`client.stream("POST", "/chat", …)` and `iter_lines()`. httpx is on the
allowlist and already the CLI's client.

Rendering is a single status line rewritten with `\r`, cleared when the
terminal event arrives, so the transcript that scrolls back contains only
`you>` and `assistant>` lines — the progress is ephemeral, as it is in Claude
Code. Elapsed seconds tick from the request start.

**When `sys.stdout.isatty()` is false, the CLI sends `Accept: application/json`
and behaves exactly as it does today.** Piping `python -m harness.cli.chat`
into a file must not produce a screenful of carriage returns, and a
non-interactive caller has nothing to do with progress frames.

### 4.5 What changes in the app

`nous-mobile` streams with **zero dependency additions**, which matters
because §2 of the mobile spec allowlists the app's packages and §9 (line 630)
forbids additions without an app-repo `DECISIONS.md` entry.

React Native's global `fetch` is XHR-backed and exposes no readable body. But
`expo/fetch` — already inside the pinned `expo` package, no new install —
returns a `FetchResponse` whose `body` getter is a real
`ReadableStream<Uint8Array>` (`node_modules/expo/src/winter/fetch/FetchResponse.ts:24`,
verified in the tree at Expo 54.0.36). `NousClient.chat()`
(`src/api/client.ts:157`) gains a streaming sibling that decodes frames and
invokes a callback; `request()` (`src/api/client.ts:93`) is untouched, so the
`Unauthorized` / `Unreachable` / `RequestFailed` discipline and the "one
origin, one credential, one module" property of that file's docstring survive
intact. `expo/fetch` is a second *implementation* inside the one door, not a
second door: same origin, same credential, same module.

In the UI, `ChatScreen`'s `sending` boolean becomes a small progress state, and
the composer's bare `ActivityIndicator` (`Composer.tsx:250`) is joined by a
line under the last turn reading what the task is doing. The app still
interprets nothing: status words come from the stream, which got them from the
state machine.

**A dropped stream is a failed turn, not a retry.** `src/api/client.ts`'s
docstring is explicit that there is "no retry loop — a failed call fails
visibly and the user decides." A stream that ends without a terminal event
surfaces as a `Unreachable`-shaped failure and the user re-sends. Re-sending
after a drop can duplicate a committed turn; that is true of the current
non-streaming path too, and this note does not change it.

## 5. The four questions

**What new thing can the system do?** Report, during a chat turn, the durable
status of work that turn started. No new capability, no new authority, no new
egress, no new origination path, no new tool. A client learns sooner what it
could already learn afterwards.

**What must never happen?** Four things. Reply text must never be visible
before it is durable (§2). A progress frame must never carry tool output,
memory content, or model reply prose (§4.2 rule 4). A stream must never
auto-reconnect into a second committed turn (§4.1). And background work must
never run against a turn that has not released the gate (§4.3).

**Which tests prove those boundaries?** §6.

**How does it recover halfway through?** §7.

## 6. Tests

- **Visibility edge.** Force `VersionConflict` mid-turn and assert the stream
  emitted no `turn` event and no fragment of the reply, and that the terminal
  frame is `error` with status 409. Red-before-green: the same test against a
  build that emits the reply before commit must fail.
- **Terminal-event invariant.** Every offline stream test asserts exactly one
  terminal frame, in last position, for: a plain turn, a tool-round turn, a
  turn whose task settles inside the wait, a turn whose task does not settle,
  a 409, and a 500.
- **Frame content.** A property test over generated task/action rows asserting
  no frame payload contains a receipt field, an observation body, or the
  assistant reply, for any non-terminal event.
- **Idle gate.** Assert `activity.can_run_p1()` is false for the whole life of
  a streamed turn except inside the deliberate `yielded_to_background()`
  window. This is the test that would have caught §4.3's middleware hole, and
  it must be written before that repair.
- **Negotiation.** `Accept: application/json` and a missing `Accept` produce a
  response byte-identical to today's on the same fake-LLM script.
- **Classing.** The existing companion-classing test still sees exactly the
  §5.1 table; no new route appears.
- **Live.** The prompt-probe rule applies to anything the model sees, and this
  change shows the model nothing — but the *stream* is only proved live.
  `pytest -m live` gains a probe that runs a real task-originating turn over
  the tailnet and asserts ordered frames and a heartbeat inside a 45 s wait.
- **App.** Jest tests over a scripted frame sequence: ordered render, terminal
  frame, mid-stream drop, and a stream that is only a terminal frame.

## 7. Failure halfway through

- **Commit fails** → `error` frame, no reply shown, turn not durable. Same
  state as today's 409/500, and the client retries the whole turn or not.
- **Stream drops after commit** → the turn *is* durable and the client did not
  see it. This is the one genuinely new state, and it is recoverable rather
  than lost: the reply is in the transcript, and both clients already have a
  session-reload path (`GET /sessions`, and the app's Conversations screen).
  The CLI prints that the connection dropped and names the session id.
- **Stream drops before commit** → the turn may or may not commit; the
  harness's generator is cancelled, and whether the commit already ran decides
  it. Identical to a client disconnecting mid-POST today.
- **The task outlives the wait** → unchanged. At `inline_task_wait_s` the turn
  answers with the pre-amendment sentence naming the task, which arrives as a
  normal `turn` frame.

## 8. Rejected alternatives

- **Client-side polling of `GET /tasks`, no protocol change.** Genuinely
  cheap, needs no ratification, and was the first proposal. Rejected by
  operator direction on 2026-08-10 in favor of doing it at the protocol level.
  Recorded because it remains the fallback if §11's open questions go badly:
  it gets most of §1's UX with a heuristic correlation and a full task-table
  read every second.
- **Token streaming of the reply.** §2 and §3. Deferred with no date.
- **A separate `/chat/stream` route.** §4.1 — a new row in the §5.1 scope
  table for no behavioral gain.
- **`EventSource` on either client.** §4.1 — cannot carry the credential,
  cannot POST, and reconnects into a duplicate turn.
- **A generic `GET /events?session_id=` progress channel.** A second
  long-lived connection per turn, a new companion-classed route, and a fan-out
  problem, to deliver strictly less than the frames already interleaved into
  the response the client is waiting on.
- **Returning immediately with the task ref and pushing the answer via the
  Phase 11 relay.** Abandons the 2026-08-10 amendment's whole premise. The
  operator is *sitting there*; the fix for a wait is to narrate it, not to
  turn a conversation into a notification.

## 9. Stop lines — proposed normative text

These are MUSTs and so cannot live here. They are drafted for insertion into
`BUILD_SPEC_MOBILE.md` §9, replacing the "SSE/streaming in v1" line at 628:

> - **Token streaming of assistant reply text.** The reply MUST reach a client
>   exactly once, in a single terminal frame, after the §5.1 turn commit has
>   returned. No partial, provisional, or pre-commit reply text may be sent on
>   any transport. Out entirely, not deferred to a milestone.
> - **A second transport.** WebSockets, a long-poll channel, a push SDK, or
>   any connection that is not the client's own `POST /chat`. The progress
>   stream is frames on the response the client is already waiting on.
> - **Automatic reconnection of a chat stream, on any client.** A dropped
>   stream is a failed turn the human re-sends; a client that reconnects on
>   its own can commit the turn twice.
> - **Progress frames carrying content.** A non-terminal frame may carry task
>   and action identifiers, durable status values, plan step text, and
>   registry tool ids, and nothing else. Never tool output, never retrieved
>   memory, never model reply prose.

## 10. What ratification requires

1. A `DECISIONS.md` entry ratifying this note, on the M17 amendment pattern.
2. **`BUILD_SPEC.md` §6.1 step 7** (line 401) gains an amendment: the turn's
   result MAY be delivered as an SSE frame sequence under content negotiation
   on the same route, with the §4.2 rules 1–4 as MUSTs, and the §5.1
   biconditional restated — a reply frame only after the commit returns.
3. **`BUILD_SPEC_MOBILE.md` §0.2** gains a fifth numbered item lifting the §9
   SSE line, narrowed rather than removed, replaced by the four lines in §9
   above. Per this repo's standing rule, §0.2 amends four of that spec's own
   §9 lines today and this would make five — and still amends no other spec's,
   ever.
4. **`BUILD_SPEC_MOBILE.md` §1** (line 120) drops "Explicitly deferred, not
   built here" for `/chat` SSE and names the milestone that builds it.
5. `CLAUDE.md`'s phase-posture table gains the row; the invariant table gains
   "reply visible only after commit" against `api/routers/chat.py` and
   `store/sessions.py`.
6. Milestone numbering: harness-side and app-side. This is mobile-interface
   scope but the harness half is `BUILD_SPEC.md` §6.1 scope, so it is not
   simply MB8 — §11 Q1.

## 11. Open questions for the operator — CLOSED 2026-08-15

Answered at ratification; kept in full because the reasoning is the record.

1. **Milestone numbering → MB8, one milestone spanning both codebases.**
2. **Heartbeat interval → 15s stands, now measured rather than guessed.** The
   path is `tailscale serve` reverse-proxying `…ts.net/nous` to
   `100.105.88.79:8321`, which the note had not established. A real `POST /chat`
   held **51.5s with zero bytes across it and returned HTTP 200**. The proxy is
   not the binding constraint at this interval.
3. **`expo/fetch` → verified in the tree** (Expo 54.0.36,
   `FetchResponse.ts:24`); **the hardware spike is still owed**, and the
   `XMLHttpRequest` fallback stands.
4. **Progress line on the phone → collapse to a one-line summary** under the
   turn, tapping through to the existing task detail screen; re-rendered from
   `GET /task/{id}`, never stored. The CLI's stays ephemeral.

### The questions as originally posed

1. **Milestone numbering.** The harness change amends `BUILD_SPEC.md` §6.1 and
   the app change amends `BUILD_SPEC_MOBILE.md`. Is this one milestone
   spanning both codebases (as MB1–MB2 vs MB3–MB7 already do), or a numbered
   harness milestone plus an MB milestone?
2. **Heartbeat interval.** 15 s is a guess against tailscale's behavior, not a
   measurement. Worth measuring the actual idle timeout on the path the phone
   uses before pinning it.
3. **`expo/fetch` on device.** Its `ReadableStream` body is verified present
   in the tree (§4.5) but not exercised on hardware here. If it disappoints,
   the fallback is `XMLHttpRequest` with incremental `responseText` in
   `onprogress` — still no new dependency, but uglier. Worth a 20-minute spike
   on the device before the milestone is scoped.
4. **Does the progress line survive into the transcript on the phone?**
   The CLI's is ephemeral by design (§4.4). On a scrolling chat view, a
   collapsed "took 42 s, 3 steps" line under the turn may be worth keeping —
   it is durable state, so it can be re-rendered from `GET /task/{id}` on
   reload rather than stored.
