# Live deploy — originated messages over the reminder relay (2026-08-09)

Ratified in `DECISIONS.md` ("Originated messages deliver over the reminder
relay, with content"); normative text is `BUILD_SPEC_PHASE11.md` §0.2/§9 and
`BUILD_SPEC_MOBILE.md` §0.2 item 4/§9. Submodule at `1d4ade2`, harness at
`2f81499`.

## What was deployed

`docker compose up -d --build adapter` from `/root/nous`. Container
`nous-adapter-1` recreated, `healthy` within 14 s, log lines `push relay
enabled` / `adapter listening on 0.0.0.0:3457`.

The running image carries the new path (`ORIGINATED_MESSAGE_EVENT` present in
the installed `app.py`).

## The risk that was checked first

The change merges two event types into one query and adds a `LEFT JOIN
originated_messages`. If that table were absent from the live harness DB the
query would raise, and because it is now a *single* query, the existing
`scheduled_task_notice` pushes would have gone down with it — a silent
regression in the path that already worked.

Verified against the live DB before trusting the deploy:

```
tables present: ['events', 'originated_messages']
message_delivered events: 1
originated_messages rows: 1
```

## No backfill occurred

The one historical `message_delivered` event predates the relay cursor, so it
was never eligible:

| | value |
|---|---|
| `relay_state.cursor` (`harness_notices`) | 9917 |
| `message_delivered` event_seq | 8887 |
| last notice-type event_seq | 9917 |
| consumable events after cursor | 0 |

Nothing from 2026-08-07 was re-sent. The cursor sitting still at 9917 is
correct rather than stalled: it already equals the highest
`scheduled_task_notice`/`message_delivered` sequence, and the 97 later events
are other types the source does not select. `push_ledger` holds only
`nous.scheduled_task.notice` rows; no `nous.originated_message` row exists
yet, which is the expected state.

No errors, exceptions, or tracebacks in the adapter log after a full poll
cycle.

## Exposure now live

`NTFY_SERVER=https://ntfy.sh`, `NTFY_PRIVATE_MODE=false`. From the next
ratified-class delivery onward, `PushWorker._message` sends the composed body
(cap 16 KiB) in plaintext to that third-party server. This is the recorded
operator election, and `NTFY_PRIVATE_MODE=true` reverts it to
`PUSH_PRIVATE_MESSAGE` with no code change and no redeploy of anything but
the adapter's environment.

`parked_action_reminder` remains the only ratified class, so it is the only
thing that can reach this path. Its body describes why an action parked.

## Not established here

No originated message has actually traversed the relay — the deploy is
verified, the delivery is not. That happens on the next parked action, and
the first real push is worth eyeballing on the phone against what the inbox
shows.
