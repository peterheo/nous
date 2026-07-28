# Live verification — tailnet egress denial

**Date:** 2026-07-28
**Deployed commit:** `b69a12e` "Deny tailnet egress by default, ratifying one host"
**Governance:** `docs/project/DECISIONS.md`, entry of 2026-07-28.
**Host:** peter-sys. Container `nous`, image rebuilt via
`docker compose up -d --build nous`.

## What was deployed

Egress now denies Tailscale's ranges (`100.64.0.0/10`,
`fd7a:115c:a1e0::/48`) with reason `tailnet_address` unless the destination
host appears in the new `[egress].tailnet_hosts`. `config.toml` ratifies
`peter-sys.tail8078de.ts.net` alone.

## A fragile intermediate state, found during deploy

`config.toml` is bind-mounted read-only into the container, so the container
saw the new `tailnet_hosts` key as soon as the commit landed — while still
running the old image. `_Config` sets `extra="forbid"`, so the old code
*rejects* a config carrying that key:

```
$ docker compose exec -T nous python -c "from harness.config import load; load('/data/config.toml')"
LOAD FAILS: ValidationError 1 validation error for Settings
```

The running process was unaffected because it had loaded its config at
startup, before the edit. But the service declares `restart: unless-stopped`,
so any crash, daemon restart, or host reboot between the commit and the image
rebuild would have failed to boot.

**Generalizable:** on this deployment a config key is live the moment it is
written to `/root/nous/config.toml`, independent of the image. Adding a key
that the running code does not know about arms a boot failure until the
rebuild. Commit config and code together *and* deploy promptly, or add the
key only as part of the deploy.

The window was closed by the rebuild; it never fired.

## Verification, in the running container

Config and ranges loaded:

```
allowed_hosts : ('nous-search.nous-provider.workers.dev', 'peter-sys.tail8078de.ts.net')
tailnet_hosts : ('peter-sys.tail8078de.ts.net',)
reminder_host : peter-sys.tail8078de.ts.net   -> ratified
ranges        : ['100.64.0.0/10', 'fd7a:115c:a1e0::/48']
```

Policy, exercised against the deployed `EgressExecutor` with a stub resolver
and mock transport (no real packets):

| Case | Result |
|---|---|
| reminders host → `100.101.102.103` | **200** — allowed, as ratified |
| public search host → `100.101.102.103` | denied, `tailnet_address` |
| reminders host → `192.168.1.5` | denied, `private_address` |

The middle row is the finding this change closes: before it, the public
Cloudflare Worker hostname would have reached the tailnet.
The third confirms ratification grants the tailnet and nothing else.

`create_reminder` still registers: hosts
`('peter-sys.tail8078de.ts.net',)`, confirmation `always`, receipt class
`verifiable`. `web_search` and `web_fetch` unaffected.

## Health

Before and after, `sh deploy/check-nous.sh` exit 0:

```
Harness status: ok
Worker: alive=True crashes=0
Jobs: queued=0 running=0 dead=0
WAL size: 0 bytes
```

Containers: `nous` healthy, `nous-adapter-1` healthy, `nous-vikunja-1` up.
No errors or tracebacks in `docker compose logs nous`.

## Side effect to disclose

The policy probes ran against the production database and therefore wrote
**two real `egress_denied` rows** to the `events` table, both under
`trace_id = t_probe`:

```
{'host': 'nous-search.nous-provider.workers.dev', 'reason': 'tailnet_address'}
{'host': 'peter-sys.tail8078de.ts.net',           'reason': 'private_address'}
```

They are accurate records of denials that genuinely occurred, so they are
left in place rather than deleted — the audit log is append-only by
construction and editing it to tidy up would be worse than the noise. Anyone
auditing denials around 2026-07-28T14:28Z should read them as operator
verification, not agent behaviour.

## Not verified here

No real reminder was created. `create_reminder` is fire-and-forget with
`confirmation_policy: always`, so exercising it end to end means writing a
real task to Vikunja; that belongs in a commissioning ceremony
(`tests/live/`), not in a deploy check. Registration and the egress path it
depends on are both confirmed above.
