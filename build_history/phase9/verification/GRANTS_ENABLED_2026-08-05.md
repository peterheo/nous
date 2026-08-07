# Live verification — `[grants].enabled = true` (2026-08-05)

Against the running deployment on peter-sys after `docker compose up -d --build
nous`. Read-only except for three deliberately-refused grant attempts, none of
which wrote a row.

## Deployment

Rebuilt and recreated the `nous` container; migration 0017 applied on startup.
`deploy/check-nous.sh` reports the same posture as before the deploy: worker
alive, 0 crashes, queue 0/0, WAL 0 bytes, status `degraded` solely because of
the pre-existing dead `job_b5c3ae6b` from the 2026-08-01 llama-gen
`--kv-unified` incident. Nothing about that job changed.

## The surface is live and empty

```
$ python -m harness.cli.grants list
{"enabled": true, "global_daily_standing_cap": 20, "grants": [], "used_today": 0}
```

The eligibility ledger reports **97 pairs, 0 eligible**. The deepest pair in all
of production history is `mcp.exa.get_contents` at 9 clean over 2.02 days,
against thresholds of 30 over 14. This is the waiver's cost, measured rather
than argued: the machinery is enabled and can issue nothing.

## All three refusal classes verified against production

| Attempt | Result |
|---|---|
| `grant mcp.exa.get_contents --shape eb43ab68…` | `mcp_snapshot_not_acked` |
| `grant create_reminder --shape 412c4af0…` | `pair_not_eligible` |
| `grant not_a_tool --shape 412c4af0…` | `tool_not_registered` |

`standing_grants` remained empty throughout.

## One finding worth recording

The first refusal on an MCP tool is `mcp_snapshot_not_acked`, not
`pair_not_eligible` — and it is correct. Production MCP tools carry policy rows
with `acked_snapshot_sha256 = NULL` because acking is only required when an
operator relaxes a policy or clears drift; a tool running under the default
`confirmation_policy = "always"` never needed one. §6.3 refuses a grant on any
tool whose current snapshot is un-acked, so **granting standing authority over
an MCP tool now requires an explicit `mcp ack` first**, even when nothing has
drifted. That is the spec's rule working as written rather than an obstacle to
route around: standing authority over a schema no human ever acknowledged is the
exact condition §6.6's drift rule exists to end.

A CLI defect was found and fixed during this verification: a 409 refusal raised
`HTTPStatusError` and the operator never saw which rule refused them. Refusal is
the expected outcome of most grant requests, so `harness/cli/grants.py` now
reports it as `{"refused": "<reason>"}`. The container was rebuilt after the fix
and the table above is from the rebuilt image.

## Posture

`docs/gates/PHASE9_GATES.md` regenerated against `/data/harness.db`: PASS, with
0 ungranted unattended executions, 0 budget overruns, 100% forfeiture within one
dispatch, and 0 model-context leaks. Every one of those is zero-over-zero in
production today; the numbers that carry weight are the ones from the offline
abuse suite, and the gate report says so in its own review section.
