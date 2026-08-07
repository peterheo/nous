---
name: operate-nous
description: Operate the live Nous deployment on peter-sys — check health, deploy a code or config change, read logs and audit events, drive the operator CLIs (task, memory, mcp, schedule, ingest, jobs, grants, lifecycle), diagnose task death or dead jobs, and verify backups. Use whenever the request touches the running harness rather than the source tree: "is nous up", "restart/redeploy nous", "why did this task die", "requeue the dead job", "what's in the queue", "check the container", "enable a config switch".
---

# Operating Nous

## Where everything runs

Everything is on **peter-sys** — this shell is on it. Nothing needs to be
copied anywhere.

| Piece | Where | Control |
| --- | --- | --- |
| Harness API | container `nous`, host networking, bound `100.105.88.79:8321` | `docker compose` in `/root/nous` |
| Reminders stack | containers `nous-vikunja-1`, `nous-adapter-1` | same compose project (included from `deploy/nous-reminders`) |
| Generation model | `http://peter-sys:11235` | `systemctl status llama-gen.service` |
| Embedding model | `http://peter-sys:8888` | `systemctl status llama-embed.service` |
| Durable state | `/data/harness.db` in the container = volume `nous_nous_data` | never edit by hand |
| Config | `/root/nous/config.toml`, bind-mounted read-only at `/data/config.toml` | edit on host, restart container |
| Bearer token | `HARNESS_TOKEN` in `/root/nous/.env` | source it; never print or log the value |

Run every `docker compose` command from `/root/nous` — the compose project
lives there and the reminders stack is included into it.

## Check health first

```sh
sh deploy/check-nous.sh
```

Prints harness status, worker liveness and crash count, queue depth
(queued/running/dead), last LLM call, and WAL size; exits nonzero if status is
not `ok` or the WAL exceeds 64 MiB. A growing WAL means a reader is blocking
checkpoints — that is a real defect, not noise.

`docker ps` is second-order evidence: the healthcheck hits `/health`, so an
unhealthy container means a dead or stalled worker or waiting dead jobs, not
merely a process that stopped accepting HTTP.

## Deploy a change

```sh
set -a && . ./.env && set +a          # HARNESS_TOKEN, needed by the container
docker compose up -d --build nous     # code change in harness/ or servers/
docker compose restart nous           # config.toml only — it is bind-mounted
sh deploy/check-nous.sh               # always verify after
```

Rebuilding is part of deploying any `harness/` or `servers/` change; the image
installs `requirements.lock` then `pip install --no-deps -e .`, so a dependency
change also needs `uv export --no-dev --no-emit-project -o requirements.lock`
committed alongside `uv.lock`.

Deploys are outward-facing on a single-user production system holding all
durable personal state. Confirm with the operator before rebuilding, restarting,
or flipping a config switch unless they just asked for it.

## Reaching the harness

Two families, and picking the wrong one is the usual first stumble.

**HTTP CLIs** — run on the host, dial the API, need the token:

```sh
set -a && . ./.env && set +a
nous list                              # /usr/local/bin/nous sets NOUS_CONFIG for you
nous status task_1234abcd
.venv/bin/python -m harness.cli.memory search timezone
```

`task` (via the `nous` launcher), `memory`, `mcp`, `schedule`, `ingest`,
`lifecycle`, `grants`, `chat`, `agent_ui`.

**Store-only CLIs** — read the database directly, so they must run *inside* the
container, where the DB is and the working directory is `/data`:

```sh
docker compose exec -T nous python -m harness.cli.jobs list
docker compose exec -T nous python -m harness.cli.jobs show job_1234abcd
docker compose exec -T nous python -m harness.cli.jobs requeue job_1234abcd
```

`jobs` and `reembed`. `jobs requeue` has no HTTP surface by design — it is an
operator act by construction, so no tool-execution context can reach it.

Never open the database with raw SQL. Read-only inspection goes through
`harness/store/`:

```sh
docker compose exec -T nous python -c '
from harness.config import load
from harness.store import db, events
database = db.Database("harness.db")
for event in events.list_by_types(database, ("job_dead", "job_failed"), limit=10):
    print(event.event_type, event.created_at, event.payload)
'
```

## Logs and the audit record

```sh
docker compose logs --tail=200 nous
docker compose logs -f nous
```

Logs are stderr only at `NOUS_LOG_LEVEL` (default WARNING) and are *not* the
record of what happened — the `events` table is. Use logs for crashes and
startup failures; use events for anything about a task, tool call, memory
write, or confirmation.

## Diagnosing a dead or stuck task

The recurring root causes on this deployment have been recovery paths that
leave the agent no legal next move, not model failure. Work in this order:

1. `nous status <task_id>` — budgets, current step, failure text.
2. Events for that task (`events.latest_for_task`, or `jobs show` if a job
    backs it) — the decision that ended it and the message the agent saw.
3. Ask whether the failure message *names a legal alternative*. A recovery or
    denial message that only says what was rejected reliably burns the retry
    budget until the task dies; that is a harness defect to fix, not operator
    error.
4. Check the tool side: a dead MCP backend leaves the catalog after
    `[mcp].unreachable_call_limit` consecutive unreachable calls (2), which is
    deliberately below `max_consecutive_failures` so a dead backend stops
    costing strikes before it kills the task. `python -m harness.cli.mcp list`
    shows server state.
5. Dead jobs are invisible everywhere except the jobs CLI. Check
    `jobs list --status dead` before concluding the queue is clean.

## Feature switches

`config.toml` switch state is governed, not a preference. Live now:
`[ingest]`, `[artifact_memory]` (calendar projection), `[schedules]`,
`[grants]` (enabled 2026-08-05; the ledger reports zero eligible pairs across
76, so `POST /grants` currently refuses every request that can be made — turning
it off restores Phase 6 behavior exactly), and `[initiative]` (enabled
2026-08-07 with exactly one ratified class, `parked_action_reminder`).

Dormant and **not** to be enabled without their recorded preconditions:
`[lifecycle]` (entry was by operator waiver — re-measure first) and Stage D
answer distillation (`answer_distillation_enabled` false, shadow true —
enabling is two steps: switch on with shadow left true, review
`answer_claim_shadow` events, only then set shadow false).

Ratifying another initiative message class and widening an MCP tool allowlist
are each separate operator-recorded acts. The `phase-posture` skill carries the
current posture; read it and `docs/project/DECISIONS.md` before changing any
switch, and record the change in DECISIONS.md.

## Backups

Daily at 03:30 UTC via `nous-backup.timer`: sqlite backup API inside the
container, `PRAGMA integrity_check`, then plaintext copies on two disks
(`/var/backups/nous`, `/mnt/backup-disk/nous-backups`). The mirror step refuses
to run if the second disk is not mounted.

```sh
systemctl status nous-backup.timer
ls -la /var/backups/nous/daily/ /mnt/backup-disk/nous-backups/daily/
deploy/backup/nous-restore-drill.sh     # quarterly and before each phase gate
```

The database is personal data: it leaves the machine only encrypted and only by
an explicit recorded decision. No cloud sync is configured, and adding one
reopens the RISKS.md sensitivity row.

## After a live change

Anything verified against the running system gets its own file under
`build_history/phase<n>/verification/`, plus a `PROGRESS.md` paragraph, and a
`DECISIONS.md` entry if a switch, threshold, or spec deviation moved.
