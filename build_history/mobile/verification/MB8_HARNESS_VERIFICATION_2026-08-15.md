# Live verification — MB8 harness half: the chat progress stream (2026-08-15)

Ratified earlier the same day (`DECISIONS.md`); this is the build of the harness
and CLI halves. The `nous-mobile` half landed the same day and is summarised at
the end.

Offline: 690 passed, 10 deselected (six new). `ruff check` and
`ruff format --check` clean. Deployed with `docker compose up -d --build nous`;
`check-nous.sh` unchanged across the deploy.

## What was built

`POST /chat` negotiates on `Accept`. `text/event-stream` gets a
`StreamingResponse` of frames; every other `Accept` is byte-identical to before.
No new route, so §5.1's scope table and `COMPANION_ROUTES` are untouched.

One pipeline. `_run_turn` was lifted to module scope and is called by both
paths; it takes an emitter that is a no-op on the JSON path. There is still
exactly one `commit_turn` call site, which is the property that keeps the two
deliveries from drifting.

## The visibility edge

The reason this was deferred, and the first test written. `_run_turn` returns a
terminal `("turn", …)` only after `commit_turn` has returned; a `VersionConflict`
returns `("error", {status: 409, …})` and the reply never reaches the wire.
Asserted directly: with `commit_turn` patched to raise, the streamed body
contains no `turn` frame, no fragment of the scripted reply, and
`sessions.list_turns` is empty.

## The idle gate — a real hazard, and a false negative on the way to proving it

`DESIGN_CHAT_PROGRESS_STREAM.md` §4.3 predicted that `track_chat_activity` would
release the gate when a `StreamingResponse` *starts*, leaving background work
free to run against a live turn. Confirmed and repaired: the middleware now
wraps `response.body_iterator` so accounting spans the generator, in one
accounting site rather than two.

Worth recording because it nearly went the other way. A first probe appeared to
show the hazard *not* reproducing — but it gated `FakeLLM.chat` while a
non-smalltalk turn answers through `chat_structured`, so the turn had already
finished before the gate was sampled and the old middleware looked correct. With
both entry points gated the red/green is unambiguous: the test fails on the
original middleware and passes on the repair. An unreproducible hazard and a
badly instrumented test look identical from the outside.

## Live, through the path the phone uses

`tailscale serve` → `…ts.net/nous` → `100.105.88.79:8321`, a task-originating
turn. 48 s that used to be silent:

```
11:07:17  event: accepted   {"session_id":"sess_ed2a4cbb","trace_id":"trace_1564058a"}
11:07:20  event: task       {"goal":"what is the weather in Oslo right now?","status":"queued",…}
11:07:23  event: task       {"status":"planning",…}
11:07:30  event: task       {"status":"running","step":{"seq":1,"of":2,"description":"Search the web…"}}
11:07:32  event: task       {"status":"waiting_for_tool","step":{"seq":1,"of":2,…}}
11:07:35  event: task       {"status":"running","step":{"seq":2,"of":2,"description":"If the search snippet…"}}
11:07:59  event: task       {"status":"running",…}
11:08:02  event: task       {"status":"completed",…}
11:08:05  event: turn       {"response":"It's currently about 66°F (19°C) in Oslo…"}
```

`accepted` first carrying the session id, one terminal frame last, and nothing
between them but identifiers, durable statuses, plan step text, and tool ids.

One defect found and fixed from this run, and the trace above is the *pre-fix*
one: frame two repeated `queued` saying nothing new, because the goal rides only
the first frame and its absence made the second compare unequal. The goal is now
compared out and added on emission, so the shipped build emits ten task frames
here rather than the eleven shown.

## CLI

Streams when `sys.stdout.isatty()`, plain JSON otherwise. Driven through a real
pty:

```
you> what is the capital of Norway?
  thinking… 0s
  started a task: "what is the capital of Norway?" — queued 4s
  planning 5s
  step 1/1: Answer the factual question directly; no tool needed. 10s
  completed 13s
assistant> The capital of Norway is **Oslo**.
```

The progress line is rewritten with `\r` and erased on the terminal frame, so
the scrollback holds only `you>` and `assistant>`. Piped, the same message
produced `you> assistant> Hi! How can I help you today?` — unchanged from
before. No reconnection on a drop: the CLI reports the drop and names the
session, because a client that retried on its own could commit the turn twice.

## Heartbeat

`: keep-alive` every 15 s. Measured at ratification rather than guessed: the
same proxy tolerated 51.5 s of total silence and answered 200, so this is
conservative for this deployment and exists for networks it is not measured on.

## The app half

Built the same day (`nous-mobile` 5a22622): `chatStreamed` beside `chat`, the
progress line under the composer, and the collapsed
`took 33s · 2 steps · 3 tools` summary tapping through to the existing task
screen. 17 suites / 108 tests green, `tsc --noEmit` and eslint clean, including
five new tests over a scripted frame sequence with a payload split mid-frame
across two chunks.

Two things worth carrying forward. `expo/fetch` cannot be loaded by jest at all,
and importing it statically broke four unrelated suites that merely import the
API client — a dynamic import was tried and rejected (jest's CJS VM refuses it
without a global flag for a local problem), so the import stays normal and
`package.json` maps the module to a stub that throws if reached. And **no device
build has been verified at any point in that repository**, so `expo/fetch`'s
`ReadableStream` body is confirmed present in the tree and confirmed nowhere
else. The §11 Q3 hardware spike is owed before the app half is green.
