# The first assistant-originated message (2026-08-07)

Live verification that Phase 11 works end to end on this deployment, run
immediately after `[initiative].enabled` moved false → true and
`parked_action_reminder` was ratified.

## Why a probe and not the real watcher

The mailbox watcher this was enabled for could not be built yet — its Gmail
query is fixed at template creation and is also the grant shape, so choosing it
wrongly costs a fresh 14-day eligibility clock. The initiative path does not
depend on which tool the task calls, so it was verified on `get_current_time`:
local, ungated, side-effect-free, and already the heartbeat template's tool.

## What ran

```
21:04:48  template initiative-probe  message_class_id=parked_action_reminder
21:04:53  schedule_db46c898  cron '8 21 * * *'  next_fire 21:08:00Z
21:08:00  fired → task_87c023a1
21:08:21  composed and delivered  message_8de2701a
```

Delivered content, exactly as stored:

```
Scheduled action reminder
Task: Report the current UTC time. …
Task status: completed
Action: get_current_time (completed)
Sources: task_87c023a1, action_e68b9b0a
```

`hold_reason: null`, `delivered_at` set on the first `reserve_delivery` call —
so the class was active, the global mute was off, 21:08 UTC (17:08 EDT) was
outside quiet hours, `timely` priority skipped the digest window, and neither
the class budget of 3 nor the global 6 was reached. Every gate in
`reserve_delivery` was exercised in its passing direction by one message.

Both probe records were removed afterwards, schedule first — a live schedule
pins its template. The delivered message stays; it is the audit record.

## What this proves and what it does not

**Proves** the seam that was broken until today: a template carrying a
`message_class_id` joins to an active class, `pending_message_action` returns
the task's newest uncomposed action, and the worker's post-surface hook
composes and reserves delivery. Before the CLI repair no template could carry
that column, so this path had never once run.

**Does not prove** the parked branch. This task completed; the watcher will sit
at `waiting_for_user` with a pending action instead, and
`pending_message_action` admits both statuses from the same predicate. The
difference is one `action_status` field in the rendered text, and the store
test covers the predicate — but it has not been observed live, and should be on
the watcher's first fire.

**Confirms the content bound.** The message names the goal, the task status,
the tool, and the source ids, and nothing else. There is no field on
`CompositionSource` for an observation or a tool result, so a watcher can
report that mail is waiting on a confirmation and never what the mail said.
Recorded here because it is the fact most likely to be misremembered as a
limitation of configuration rather than of design.
