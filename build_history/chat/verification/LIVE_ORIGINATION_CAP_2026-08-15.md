# Live verification — the origination cap counts in flight

Date: 2026-08-15
Change: `count_in_flight_for_session` (commit `d369c3c`, branch
`fix/origination-cap-in-flight`)

## Deploy

`docker compose up -d --build nous` on peter-sys. Image rebuilt, container
recreated and started. `deploy/check-nous.sh` after: worker alive,
`crashes=0`, `queued=0 running=0`, WAL 0 bytes.

Status reads `degraded` both before and after, from **3 dead jobs dated
2026-08-06** — nine days old, `extract` and `agent_step` kinds, untouched by
this deploy and not caused by it. Left in place: requeuing nine-day-old jobs
is a separate operator decision.

## What the live database shows

Counted across all 112 sessions holding tasks, comparing the shipped counter
against the one it replaced:

```
session               total  in_flight   old_blocked  new_blocked
sess_c349fad7             8          0   True         False
sess_09c51e16             7          0   True         False
sess_8d7d98d6             4          0   True         False
sess_a90445e7             4          0   True         False
sess_8f3af438             4          0   True         False
sess_08ba28fd             3          0   True         False
sess_bcdd3680             3          0   True         False
sess_013bd0a9             3          0   True         False
```

**Eight sessions were permanently starved** by the old lifetime counter — at
the cap of 3 with *nothing actually running*. Every one of them has zero tasks
in flight and can originate again. No session on this deployment currently has
any task in flight, so the cap is binding on nothing at all right now, which is
the correct state for an idle queue and was not the state the old counter
reported.

This measures the fault directly: the counter is what was wrong, and it is what
was checked against production data rather than a fixture.

## Scope of this verification

Verified live: the deployed counter, against 112 real sessions.

Verified offline only: the router path that compares it and renders the
refusal (`tests/integration/test_chat_origination.py`). No live chat turn was
sent, because originating one on a starved session would put real durable work
with real external calls on a production system to prove a branch the offline
suite already covers. No prompt changed, so the "probe a prompt change live"
rule does not apply — the refusal is rendered by code and returned verbatim,
never passed through the model.

Owed, if wanted: one real turn on `sess_c349fad7` (the 8-task session) to
exercise origination end to end through the phone's path.
