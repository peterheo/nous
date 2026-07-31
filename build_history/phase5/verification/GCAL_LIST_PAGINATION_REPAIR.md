# Live verification — Google Calendar listing pagination

- **Date:** 2026-07-31
- **Change:** `build_history/phase5/implementation/GCAL_LIST_PAGINATION_REPAIR.md`
- **Deployed:** image rebuilt, container recreated, health `ok`, worker alive,
  queue empty, WAL 0 bytes.

## Drift ceremony

The `list_events` description and input schema both changed, so discovery on
restart raised drift and reverted the tool's policy, as Phase 5 §6.6 requires:

```text
2026-07-31T00:23:33Z mcp_drift_detected  server mcpsrv_9b5590d8 tool list_events
2026-07-31T00:23:33Z mcp_policy_reverted server mcpsrv_9b5590d8 tool list_events
2026-07-31T00:24:05Z mcp_policy_set      acked bf81743108c52e97…
```

`python -m harness.cli.mcp ack gcal list_events` acked snapshot
`bf81743108c52e97…`, which matches the stored snapshot hash. The four gcal
tool-policy rows carry null override fields both before and after — that is
their resting state on this deployment, not residue from the revert. No
standing grant was suspended, because none exists (`[grants].enabled = false`,
zero rows).

## Read-only live call

The same window `task_e1b96871` asked for, through the real manager, the real
credential, and the real bridge:

| Window | Before | After |
|---|---|---|
| Aug 3 → Aug 9 | 25 rows (24 + 1 dropped), last event Thu Aug 6 17:45, `truncated: false` | 35 rows, Aug 3–8, `truncated: false` |
| Friday Aug 7 | absent | 5 events |
| Saturday Aug 8 | absent | 3 events |
| Listed fields | `description, end, event_id, location, start, status, summary` | `end, event_id, start, status, summary` |

Per-day counts after the change: Aug 3 → 6, Aug 4 → 7, Aug 5 → 7, Aug 6 → 7,
Aug 7 → 5, Aug 8 → 3.

Two effects are separable in that table. Pagination restored Friday and
Saturday, which were never fetched. The narrowed projection restored the events
the detector had been dropping — Aug 4 and Aug 6 each gained one over the
receipt stored in `task_e1b96871`, matching the `dropped: 1` and `dropped: 3`
recorded in that task's `tool_result_redacted` events.

A second call bounded to Friday alone returned the same 5 events, confirming
the day was populated all along and the original window simply never reached
it.

## Suite

499 offline tests pass, 6 live ceremonies deselected. `ruff check .` and
`ruff format --check .` clean.
