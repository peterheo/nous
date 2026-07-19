# Live Verification — First Server Attach: nous-status

- **Verified:** 2026-07-19, against the production container (`nous`,
  image rebuilt from `b465ddd`), the live database, and the live
  generation model (Qwen3.6-27B at peter-sys:11235)
- **Verdict:** complete — this record closes the live-verification gap
  recorded in `M21_VERIFICATION.md`
- **Server:** `mcpsrv_c8d35ac2`, stdio, `/usr/local/bin/python3.12
  /app/servers/nous_status.py --disk root=/ --disk data=/data
  --store-dir /data --backup-dir /data/backups`

## Ceremony evidence

| M21-gap element | Evidence |
|---|---|
| Attach with recorded purpose | `mcp_server_added` 2026-07-19T04:23:02Z; purpose in the `mcp_servers` row |
| Fail-closed on broken spawn | Pre-fix enable: `mcp_server_enabled` → `mcp_server_connect_failed` → `mcp_server_disabled`, all evented, secret-free |
| Connect + discovery | `mcp_tools_registered {count:4}` → `mcp_server_connected` → `mcp_server_process_started`; CLI `test` returned all four tools with sanitized schemas |
| Drift detection on a real change | v1.0.1 description improvement → `mcp_drift_detected` with old/new snapshot SHA-256 at reconnect (04:33:56Z) |
| Re-acknowledgement | CLI `ack nous-status server_info` → `acked_snapshot_sha256` equals the new hash `3a550a52…` |
| Confirmed `tools/call` inside a task | Task `task_0a780ee7`: three `mcp.nous-status.*` actions each parked `requires_confirmation: true` with argument hash + disclosure hash + idempotency key, executed only after CLI confirmation |
| Real result | `finish.result` reported actual numbers (root/data 22.9% used, ~1.7 TB free; harness.db 4.8 MB) and flagged the unconfigured backup directory as the top operational risk |

## Defects surfaced live (each fixed + regression-tested before proceeding)

1. **Compact-JSON secret false positive** (`7f2946a`): both operator
   surfaces scanned `model_dump_json()`, whose whitespace-free output is
   one giant token above the 4.5-bit entropy threshold; the registration
   was rejected as `high_entropy` with no secret present. Fixed by
   scanning string leaves individually; regressions on both surfaces.
2. **Missing stdio state_dir** (`1e5f7e3`): first enable failed
   `FileNotFoundError` because nothing created the harness-owned spawn
   cwd. Fixed at the spawn site; M18 real-spawn test now starts from a
   nested nonexistent state_dir.
3. **Cross-task cancel-scope teardown** (`b465ddd`): enable connected on
   one request task, `test` tore down from another, and the SDK's anyio
   scopes raised. Sessions now run inside a dedicated owner task that
   unwinds the exit stack in place; regression drives connect, reconnect,
   and disconnect from three different tasks against a real spawn.

## Notes

- The proposed policy relaxation (`server_info` → `not_required`) was not
  performed; deny-biased defaults remain on all four tools. Recorded as
  an open operator option in `DECISIONS.md`.
- The result exposed that `/data/backups` does not exist — the
  `OPERATIONS_DURABILITY` Workstream B trigger, now visible in-band.
