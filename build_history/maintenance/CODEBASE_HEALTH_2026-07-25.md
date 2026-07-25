# Codebase health and resiliency plan — implementation record

- **Date:** 2026-07-25
- **Scope:** every item of `docs/plans/CODEBASE_HEALTH_AND_RESILIENCY_PLAN.md`.
- **Authority:** operator direction, recorded in `docs/project/DECISIONS.md`
  2026-07-25 ("Codebase health and resiliency plan executed"). The plan is a
  plan, not a spec; no stop line is amended, and two items strengthen existing
  posture.
- **Verdict:** implemented and verified offline. 696 offline tests pass (663 at
  review time plus 33 new), `ruff check .` and `ruff format --check .` clean.
- **Live verdict:** not deployed. Deploying needs an image rebuild, which now
  also picks up the pinned `requirements.lock`.

## What shipped, by plan item

| Item | Change | Where |
|---|---|---|
| 1.1 | Egress resolves once and connects to the vetted IP, with `Host` and TLS SNI preserved; blocking resolve moved off the loop | `harness/tools/egress.py` |
| 1.2 | Integer receipt fields compared as integers, not through `float` | `harness/memory/answers.py` |
| 1.3 | Operator-context guard on every `/memory` and `/core-memory` mutation and on `POST /task/{id}/confirm`; header contract documented | `harness/api/app.py`, `README.md` |
| 2.1 | `jobs.fail` records the exception type and a redacted, bounded message; same for agent steps and MCP connect failures | `harness/store/jobs.py`, `harness/jobs/worker.py`, `harness/api/app.py` |
| 2.2 | `Worker.run` survives iteration failures with 1 s→60 s backoff, a crash counter and a `worker_iteration_failed` event; the lifespan supervises and restarts the task, bounded to 12 restarts per hour | `harness/jobs/worker.py`, `harness/api/app.py` |
| 2.3 | `/health` reports worker liveness, crash count and queue depth and degrades on a dead, stalled or dead-job condition; compose healthcheck added | `harness/api/app.py`, `docker-compose.yml` |
| 2.4 | `python -m harness.cli.jobs` — `list [--status]`, `show`, `requeue` | `harness/cli/jobs.py`, `harness/store/jobs.py` |
| 2.5 | Stdlib logging to stderr with a truncate-and-redact helper | `harness/diagnostics.py` and its four call sites |
| 3.1 | Maintenance scan throttled to `[jobs] maintenance_interval_s` (default 30 s) and narrowed to one grouped query | `harness/jobs/worker.py`, `harness/store/jobs.py`, `config.toml` |
| 3.2 | Long-lived HTTP clients for generation, embedding and egress, closed from the lifespan | `harness/llm/client.py`, `harness/tools/egress.py` |
| 3.3 | Measured, not built; only the `mkdir` hoist shipped | `harness/store/db.py` |
| 3.4 | Active-step criteria computed once per iteration; completed steps not re-validated per write action | `harness/agent/loop.py` |
| 4.1 | `src/`, `config.yaml`, `eval/` deleted; ruff's `extend-exclude` dropped | repo root, `pyproject.toml` |
| 4.2 | Empty root `harness.db*` removed; the documented doc moves completed | `docs/project/`, `docs/design/`, `CLAUDE.md` |
| 5.1 | Hash-pinned `requirements.lock` installed before `pip install --no-deps -e .` | `Dockerfile`, `requirements.lock`, `uv.lock` |
| 5.2 | One retry for transport-level generation failures; never for status errors, never for `embed` | `harness/llm/client.py` |
| 5.3 | `RISKS.md` row only, as proposed | `docs/project/RISKS.md` |
| 5.4 | WAL size alert, with the `/health` read | `deploy/check-nous.sh` |

## Tests added (33, all in `tests/maintenance/` unless noted)

- `test_worker_resiliency.py` (7) — redaction and truncation of error detail;
  `job_failed` carries `error_type`/`error_detail`; a secret in an exception
  message arrives redacted; the loop survives two failing claims and backs off
  1 s then 2 s before a healthy 0.25 s poll; a permanently failing loop grows to
  the 60 s cap instead of spinning; a healthy iteration advances the liveness
  marker.
- `test_operator_context.py` (2) — nine state-changing routes return 403 with
  `x-nous-tool-execution` and their normal status without it.
- `test_egress_pinning.py` (7) — the socket targets the vetted address with the
  real `Host` and `sni_hostname`; a resolver that flips to `127.0.0.1` on the
  second answer is denied and never reached; the port survives pinning; the
  egress client and the per-server LLM pools are built once; one transport blip
  is retried on `chat` but not on `embed`; a 503 is never retried.
- `test_maintenance_throttle.py` (4) — four poll ticks run one scan; the scan
  runs again after the interval; interval 0 restores per-tick behaviour; the
  grouped query selects exactly the sessions the per-session loop selected.
- `test_criteria_revalidation.py` (1) — a completed step's validator is not
  re-invoked by a later write action, and the active step's criteria are
  evaluated once per iteration (this test fails against the previous code with
  `2 == 1`).
- `test_health_and_jobs_cli.py` (10) — health reports a live worker and an empty
  queue, degrades on a dead job, a cancelled worker task and a stall, and stays
  offline-safe; the CLI lists, explains and requeues a dead job, refuses a live
  one, reports an unknown one, and filters events to the requested job.
- `tests/answers/test_verification.py` (+2) — 2**53+1 claimed as 2**53 is a
  `value_mismatch` and the exact value verifies; a fractional claim on an
  integer field still takes the tolerance path.

## Measurements

**Plan 3.3 (store connection reuse) — measured, and the position holds.**
Scratch benchmark, not shipped:

| Quantity | Measured |
|---|---|
| `connect()` + close | 0.62 ms |
| Connections per `/chat` turn | 6 → 3.7 ms |
| Connections per agent iteration | 20 → 12.4 ms |
| Share of a 6 s chat turn | 0.06% |
| Share of an 8 s agent step | 0.15% |

The plan's reopen condition is a measured end-to-end path attributing >5% of its
latency to connection setup. At 0.06% and 0.15% that is two orders of magnitude
away, so `transaction()`'s connection-per-call semantics — which the three
BUILD_SPEC §5.1 contracts are built on — stay exactly as they are. The
`self.path.parent.mkdir` call moved from `connect()` into `Database.__init__`,
which is the cheap, safe subset the plan named.

**Image build.** `docker build` succeeded against the pinned lock and the
resulting image imports `fastapi 0.139.0`, `httpx 0.28.1`, `pydantic 2.13.4`
and `harness.api.app`. Regenerating the export revealed that the committed
`uv.lock` predated the `mcp` dependency: a `--frozen` export omitted `mcp` and
its whole subtree, so the lock was refreshed (410 added lines, zero changed
pins) and `requirements.lock` exported from it.

## Gate posture after the change

All five generated posture reports were regenerated and all still read PASS:
`PHASE4_GATES.md` (6 scenarios), `PHASE5_GATES.md`, `PHASE6_GATES.md`,
`PHASE7_GATES.md` (5 scenarios), `PHASE8_GATES.md` (8 scenarios). For four of
them only the generation timestamp changed. `PHASE2_GATES.md` and
`PHASE3_GATES.md` were not regenerated: they record measurement campaigns, not
a scan of current code.

Two things surfaced while doing it, both worth an operator's attention rather
than a silent fix:

1. **`PHASE7_GATES.md` was stale in prose.** Its committed "Gate reviews" block
   still described ingestion as dormant "pending the production backup/export
   prerequisite" — untrue since `[ingest].enabled = true` on 2026-07-22. The
   regenerated text is the generator's current wording. Measurements are
   unchanged.
2. **The Phase 7 and 8 generators default to `--database harness.db`**, which is
   one of the empty root files item 4.2 deleted. They were regenerated against a
   freshly initialized empty schema, which reproduces exactly what the deleted
   file provided (it held zero rows and, latterly, zero tables). A regeneration
   that is supposed to reflect *production* memory and partition counts must be
   pointed at the real database in the `nous_data` volume — worth deciding
   deliberately at the next real gate rather than inheriting a repo-root default.

## Interaction with the tailnet bind (merge of `2f2447b`)

This work was written against a loopback-only API and merged with the commit
that binds uvicorn to peter-sys's Tailscale address and makes the bearer token
mandatory on every route. Git merged the five shared files without textual
conflict, but two of the new health checks were semantically wrong afterwards
and were fixed in the merge:

- The compose `healthcheck:` and `deploy/check-nous.sh` both dialled
  `http://127.0.0.1:8321/health`, which is no longer listening, and neither sent
  a bearer token, which `/health` now requires. Both now use the bound address
  and read `HARNESS_TOKEN` from the container environment. The address is
  duplicated from the compose `command:`, with a comment on each, on the same
  terms the deployment already accepts between `command:` and `[server].host`.
- The `README.md` paragraph documenting `x-nous-tool-execution` said the
  private-address denial is what keeps a tool off the local API. That is no
  longer the whole story: the API listens on `100.105.88.79`, which sits in
  `100.64.0.0/10` and is therefore *not* private to `ipaddress`, and
  `peter-sys.tail8078de.ts.net` is an allowlisted egress host because the
  reminder adapter lives there. What stops an egress call from reaching the API
  is that egress requires `https` while the API serves plain HTTP, plus the
  now-mandatory bearer token. The paragraph was rewritten to say so. Worth an
  operator's eye: the accidental barrier is a scheme mismatch, and the tightened
  guard from item 1.3 is doing more work in this deployment than it was in the
  loopback-only one.

## Notable choices

**Redaction runs before truncation.** `diagnostics.safe_detail` redacts and then
cuts to 256 characters. The reverse order would leave credential prefixes the
detector can no longer recognise.

**Logging is deliberately narrow.** Four call sites, all of them places where
the events table is either the failing component or unavailable: worker
iteration crashes, the worker watchdog, MCP connect failures at startup and on
enable, and the `/chat` turn-commit failure path. Everything else stays in the
events table.

**The worker watchdog fails loudly rather than hot.** `Worker.run` now recovers
from its own iteration failures, so the supervisor only sees a failure of the
recovery path itself. It restarts after 5 s and gives up after 12 restarts in an
hour, logging at CRITICAL — a hard-broken loop becomes visible instead of
burning CPU.

**`_write_preconditions` now trusts the completion gate.** A step reaches
`completed` through exactly one path, the `complete_step` branch, which refuses
while any criterion fails. Re-running those validators before every
side-effecting action re-derived a recorded decision. One semantic consequence
worth stating plainly: a `file_exists`-style criterion that passed at completion
and is later invalidated — say a subsequent step deletes the file — no longer
blocks a later write, where before it would have. The plan makes that trade
explicitly ("their receipts are durable and immutable"); if the deleted-evidence
case ever matters, the place to reopen it is here.

**Health does not probe the model servers.** `/health` must stay cheap and
offline-safe, so it surfaces the timestamp and outcome of the most recent real
LLM call (`LLMClient.last_call_at`/`last_call_ok`) instead of making one. The
key is absent entirely when no call has happened, which is what the offline test
suite asserts.

**`deploy/check-nous.sh` rather than the reminders `check.sh`.** See the
DECISIONS.md entry: that script belongs to the `nous-reminders` repository and
runs where the `nous` service does not exist.
