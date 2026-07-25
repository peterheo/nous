# Codebase Health and Resiliency Plan

**Date:** 2026-07-25
**Status:** EXECUTED 2026-07-25 — every item shipped or, for 3.3 and 5.3,
resolved as the plan directed (measure; flag). Implementation record:
`build_history/maintenance/CODEBASE_HEALTH_2026-07-25.md`; governance record:
`docs/project/DECISIONS.md`, entry of 2026-07-25. Item 4.1's **[operator
decision]** was taken (delete). One departure from the text below: items 2.3
and 5.4 ship as `deploy/check-nous.sh` in this repository rather than as lines
in the reminders repo's `check.sh`, which runs where the `nous` service does
not exist.

This is a plan, not a spec. It carries no MUST/MUST NOT
authority, amends no stop line, and every item below is subject to the hard
rules in `CLAUDE.md`. Items marked **[operator decision]** need a
`DECISIONS.md` entry before any code.
**Origin:** full-codebase review of 2026-07-25 (663 offline tests green, ruff
clean at time of review). Findings are numbered as reported in that review.

## 0. Constraints that shape every item

- **Dependency allowlist is closed.** Everything here uses the stdlib or
  already-allowlisted packages. No new dependencies are proposed.
- **All SQLite access stays in `harness/store/`**; the three BUILD_SPEC §5.1
  transaction contracts are untouched by every item.
- **No stop line is weakened.** Two items (1.1, 2.x logging) *strengthen*
  existing posture; they are recorded as deviations-with-rationale in
  `DECISIONS.md` per house convention, not as amendments.
- **Test scope policy (DECISIONS.md 2026-07-21):** each item ships with its
  relevant tests; the full `pytest -q` + ruff ceremony runs once at the end,
  when the accumulated patch work is cut as a version bump.
- **Secrets discipline extends to any new output channel.** Anything this plan
  adds that emits text (log lines, event payloads, health responses) follows
  the existing rule: pattern names and exception *types*, never raw values,
  with the same `secrets.check`/`redact` backstop the events path uses.
- Every workstream ends with a short verification record under
  `build_history/maintenance/` and one `PROGRESS.md` paragraph.

---

## Workstream 1 — Security and correctness (priority 1)

### 1.1 Pin egress connections to the vetted IP (review finding 1)

**Problem.** `harness/tools/egress.py` resolves the target host and rejects
private/loopback/link-local addresses (`_authorize`, lines 114–135), but the
subsequent `httpx.AsyncClient` request performs its own independent DNS
resolution. A DNS-rebinding allowlisted host (or enabled MCP HTTP host from
`dynamic_host_provider`) can pass the check and then resolve to a private
address at request time — reaching the tailnet or the unauthenticated API on
127.0.0.1:8321.

**Change.**
- Resolve once in `_authorize`, keep the vetted address, and connect to *that
  address*: mount an `httpx.AsyncHTTPTransport` whose connection target is the
  vetted IP while the request keeps the original `Host` header and TLS SNI
  (httpx supports this via a custom transport with an explicit
  `httpx.HTTPTransport(local_address=...)`-style wiring or a resolver shim; the
  implementation detail is chosen at build time, but the invariant is fixed:
  **the socket connects to an address that passed the private-IP check**).
- The same vetted-IP requirement applies to `MCPHTTPTransport`
  (`harness/mcp/manager.py`), which already routes through the egress executor.
- Blocking DNS moves off the event loop as a side effect: wrap the resolver
  call in `asyncio.to_thread` (finding 2 of the review's latency notes).

**Tests.** Extend the egress tests with a fake resolver that returns a public
IP on first call and a private IP on second: the request must go to the first,
or be denied — it must never reach the second. Existing redirect/HTTPS/host
tests must stay green unchanged.

**Governance.** Strengthens the egress stop line; record a
deviation-with-rationale line in `DECISIONS.md`. Patch-level.

### 1.2 Exact comparison for integer answer claims (review finding 4)

**Problem.** `harness/memory/answers.py:246-248` verifies numeric claims by
converting both sides to `float` (`abs_tol=1e-9`). Above 2^53 (epoch-nanosecond
magnitudes qualify) distinct integers collapse to the same float, so a
"verified" claim can differ from the receipt — a small hole in Stage D's core
exactness guarantee.

**Change.** When the receipt field is an `int` and the proposed value parses as
an `int`, compare as integers. Keep the float path (with the existing
tolerance) only when either side is genuinely fractional.

**Tests.** Add to `tests/answers/`: an int field at 2^53+1 with a claim of
2^53 must be rejected (`value_mismatch`); the same value claimed exactly must
verify. Run the existing 40-test answers suite.

**Governance.** None — tightens verification, no schema or memory change.

### 1.3 Make the operator-context guard real or explicitly vestigial (review finding 2)

**Problem.** The `x-nous-tool-execution` header is checked in four places in
`harness/api/app.py` but set by nothing in `harness/` or `servers/`. The
operator-endpoint isolation currently rests entirely on the fact that no tool
can reach localhost (which item 1.1 hardens). Guard coverage is also
inconsistent: `POST/PATCH/DELETE /memory` and `PUT /core-memory` lack even the
header check that `/memory/{id}/partition` has.

**Change (two parts, both cheap).**
1. Apply `_require_operator_context` uniformly to every state-changing
   endpoint that a tool-execution context must never reach: all `/memory`
   mutations, `/core-memory` mutations, and `/task/{id}/confirm` (confirmation
   is *the* human act in the whole design; a tool must never be able to
   perform it, and today only the argument-binding check in the gateway stands
   in the way).
2. Document the header's contract in `AGENTS.md` (or a comment block at its
   check sites): any future component that makes tool-originated HTTP calls to
   the local API MUST attach it; the guard is defense-in-depth behind the
   egress private-IP denial, not the primary control.

**Tests.** Parametrized test: each guarded endpoint returns 403 when the
header is present, and its normal status when absent.

**Governance.** None; patch-level. (Wiring real auth for localhost is *not*
proposed — single-operator machine is the accepted trust model, per the
Docker/host-networking design.)

---

## Workstream 2 — Operability and resiliency (priority 1)

### 2.1 Record why a job failed (review finding 3)

**Problem.** `harness/jobs/worker.py` catches bare `Exception` and
`jobs.fail` records only `{job_id, kind}` — the exception class and message
are discarded, and nothing is logged. Every task-death diagnosis to date has
required reproduction instead of a single query.

**Change.**
- `jobs.fail` gains an optional `error` argument; the worker passes
  `{"error_type": type(e).__name__, "error_detail": <message>}`.
- `error_detail` is truncated (256 chars) and passed through
  `secrets.redact` before it enters the event payload — the "events record
  only the pattern name" rule stays intact because the *value* recorded is the
  redacted, bounded message, same discipline as tool observations.
- Same treatment for the agent-step failure path (`worker.py:149-156`) and for
  `enable_mcp_server` / `lifespan` connect failures in `app.py`, which
  currently swallow the reason the same way.

**Tests.** Job that raises `ValueError("boom")` → `job_failed` payload carries
`error_type: ValueError`, `error_detail: boom`; a message containing a secret
pattern arrives redacted.

**Governance.** None. Patch-level.

### 2.2 The worker loop must not die silently

**Problem (new, verified during review).** `lifespan` starts the worker with
`asyncio.create_task(worker.run())` and never observes it.
`Worker.run_once` catches exceptions *per job*, but `jobs.claim_next`,
`schedule_maintenance`, and `run_due_once` execute *outside* any try block —
one `sqlite3.OperationalError` (e.g. a lock timeout) kills the loop, and the
API keeps serving chat while every background function (summaries,
consolidation, agent steps, scheduled fires, ingestion) stops until the next
container restart. Nothing reports this state.

**Change.**
- Wrap the body of `Worker.run`'s `while True` in try/except: unexpected
  exceptions increment a crash counter, emit a `worker_iteration_failed`
  event (with 2.1's error fields), and back off (1 s, doubling to 60 s cap,
  reset on success). The loop survives.
- `Worker` exposes `last_iteration_at` (monotonic) and `crash_count` for 2.3.
- The lifespan wrapper watches the task: if it ever *does* end (bug in the
  recovery itself), log to stderr and restart it after a delay, bounded to
  N restarts per hour so a hard-broken loop becomes visible instead of hot.

**Tests.** Inject a store stub whose `claim_next` raises twice then succeeds:
the loop records two `worker_iteration_failed` events, backs off, and
processes the next job. A permanently-raising stub must not busy-spin (assert
sleep growth).

**Governance.** None. Patch-level.

### 2.3 A `/health` that tells the truth

**Problem (new).** `/health` returns a constant. Worker death (2.2), a dead
job backlog, or an unreachable generation server are all invisible to
`docker ps`, `check.sh`, and the operator.

**Change.**
- `/health` returns `{status, worker: {alive, seconds_since_last_iteration,
  crash_count}, jobs: {queued, running, dead}, llm: <optional>}`.
  `status` degrades to `"degraded"` when the worker is stalled
  (> 60 s since last iteration) or dead jobs exist.
- LLM/embedding reachability is **not** probed inline (health must stay cheap
  and offline-safe); instead the most recent LLM call's success/failure
  timestamp is surfaced if available.
- compose gains a `healthcheck:` hitting `/health` so `docker ps` and
  `restart: unless-stopped` reflect reality; `check.sh` (deploy repo) gains a
  line reading the same endpoint.

**Tests.** Health reflects a stopped worker stub and a dead job; stays `ok`
in the normal offline test path.

**Governance.** None. Patch-level.

### 2.4 Surface and requeue dead jobs

**Problem (new).** A job that exhausts `max_attempts` becomes `status='dead'`
and nothing ever shows it again — no CLI, no endpoint, no count anywhere.

**Change.** `python -m harness.cli.jobs` (new, thin, store-only): `list
[--status dead]`, `show <job_id>` (payload + its `job_failed`/`job_dead`
events via trace), `requeue <job_id>`. Requeue resets attempts and is an
operator act by construction (CLI only; no API surface, so no new
tool-reachable state transition).

**Tests.** CLI-level tests in the style of `tests/test_task_cli.py`.

**Governance.** None. Patch-level.

### 2.5 Minimal structured logging to stderr

**Problem (new).** There is not a single `logging` call in `harness/`. The
events table is the durable audit record (and stays authoritative), but when
the *database itself* is the thing failing, there is no channel at all — 2.2's
failure modes would be undiagnosable.

**Change.** Stdlib `logging` only, stderr only (journald/docker captures it),
default level WARNING. Used at exactly the places where the events channel can
be unavailable or the failure is process-level: worker iteration crashes,
watchdog restarts, lifespan connect failures, storage failures in `/chat`'s
except path. Every message follows 2.1's redaction discipline. No log files,
no rotation, no new config beyond an optional `NOUS_LOG_LEVEL` env var.

**Governance.** Deviation note in `DECISIONS.md` (the "never log secret
values" rule gains its enforcement pattern: all log strings pass through the
same truncate+redact helper as 2.1). Patch-level.

---

## Workstream 3 — Performance (priority 2)

### 3.1 Throttle `schedule_maintenance` (review finding 5)

**Problem.** Once idle, `Worker.run_once` calls `schedule_maintenance` every
250 ms poll tick. It scans **every session ever created** with a
`SUM(token_estimate)` per session, inside `BEGIN IMMEDIATE` (a write lock),
forever. The only unbounded-growth hot path in the runtime.

**Change (two independent halves).**
1. **Throttle:** the worker remembers `last_maintenance_at` and runs the scan
   at most every 30 s (config `[jobs] maintenance_interval_s`, default 30).
   Summaries and consolidation are minutes-scale processes; nothing needs
   4 Hz scheduling.
2. **Narrow the scan:** only sessions with turns newer than their last summary
   can need work, so the per-session loop starts from
   `SELECT session_id FROM turns WHERE seq > covered` shaped as one query
   (`GROUP BY session_id HAVING SUM(token_estimate) > :budget` joined against
   the summaries max), replacing the N+1 loop. The lifecycle-sweep and
   consolidation checks are already O(1) and stay as they are.

**Tests.** Existing maintenance tests keep passing with the interval forced to
0; a new test asserts a second call inside the interval schedules nothing and
issues no session queries (query-count via connection hook or a store spy).

**Governance.** None. Patch-level. New config key documented in
`config.toml` comments.

### 3.2 Shared HTTP clients (review finding 6)

**Problem.** `harness/llm/client.py` and `harness/tools/egress.py` build a new
`httpx.AsyncClient` per request — TCP+TLS setup per call over the tailnet, on
every generation, embed, and external call. The embed call sits inside the
chat path's 2-second retrieval deadline.

**Change.**
- `LLMClient` owns two long-lived `AsyncClient`s (generation, embedding),
  created lazily, closed via an `aclose()` called from lifespan shutdown.
- `EgressExecutor` owns one long-lived client configured exactly as today
  (`follow_redirects=False`); per-request timeout stays per-request. The 1.1
  pinned-transport work lands here too, so 1.1 and 3.2 ship as one change to
  avoid touching the same lines twice.
- The fake LLM and test transports keep the same interface; tests that inject
  `transport=` continue to work because the client is built around the
  injected transport once.

**Tests.** Existing suites cover behavior; add one test asserting connection
reuse via a counting mock transport (transport instantiated once).

**Governance.** None. Patch-level.

### 3.3 Store connection reuse — measure first, then decide

**Problem.** Every store call opens a fresh connection (~0.3 ms measured:
sqlite_vec load + two PRAGMAs + `mkdir`). Dozens per agent iteration, several
per poll tick. Individually trivial; collectively it is also *the* reason all
API handlers run sync SQLite on the event loop without visible stalls (each
call is short).

**Position.** Do **not** refactor now. The transaction contracts are built on
`transaction()`'s connection-per-call semantics, and the risk/benefit is
uncertain at current scale. Instead: add a lightweight timer around
`transaction()` in a scratch benchmark (not shipped) and record real per-turn
and per-iteration totals in the workstream's verification note. Reopen only if
a measured end-to-end path attributes >5% of its latency here. The cheap,
safe subset ships now: hoist `self.path.parent.mkdir` out of `connect()` into
`Database.__init__`.

**Governance.** None.

### 3.4 Stop re-validating completed steps (review finding 8)

**Problem.** `_write_preconditions` re-runs every earlier step's criteria
validators on every side-effecting action, and `run_iteration` computes the
active step's criteria twice per iteration (lines 799 and 933). O(steps²)
validator executions per task.

**Change.** Compute `_criteria` once per (iteration, step) and pass the result
where both call sites need it; `_write_preconditions` skips steps whose
completed status was already gated at completion time (their receipts are
durable and immutable — re-checking them per action adds nothing the
completion check didn't establish). Validator behavior itself is unchanged.

**Tests.** Existing agent-loop and gating tests must stay green; add one
regression test asserting a completed step's validator is not re-invoked on a
later write action (spy validator).

**Governance.** None. Patch-level — but because this touches the write-gating
path, its relevant test set explicitly includes the full
`tests/agent/` gating family, not just the new test.

---

## Workstream 4 — Repository hygiene (priority 3)

### 4.1 Retire the legacy `src/` prototype (review finding 9) **[operator decision]**

`src/` (plus `config.yaml` and `eval/`) is a complete parallel prototype —
excluded from ruff, pytest, and packaging, unmentioned in `CLAUDE.md`, with
module names (`memory`, `executive`, `pipeline`) that collide conceptually
with `harness/`. Recommendation: **delete it** (git history preserves it; the
last commit touching it is `3805a24`). If any part is still referenced as a
predictive record, the alternative is one paragraph in `CLAUDE.md` declaring
it frozen legacy. Either way the ambiguity ends.

### 4.2 Stale files and stale notes (review finding 10)

- Delete the empty root `harness.db` / `-shm` / `-wal` (zero tables; the real
  DB lives in the `nous_data` volume). Verify emptiness again at execution
  time before deleting.
- Complete the documented pending move: `DECISIONS.md`, `PROGRESS.md` →
  `docs/project/`; `cognitive_agent_harness_design_v7.md` → `docs/design/`;
  update the `CLAUDE.md` paragraphs that describe them as "pending".
- `config.yaml` goes with 4.1.

**Governance.** 4.1 needs its `DECISIONS.md` entry; 4.2 is mechanical
(`git mv` + doc text), recorded in the same entry.

---

## Workstream 5 — Further resiliency proposals (priority 3, each independently optional)

### 5.1 Reproducible Docker image builds (new)

**Problem (verified).** The Dockerfile runs `pip install -e .` against
unpinned `pyproject.toml` ranges. `uv.lock` pins the dev environment, but the
*production image* re-resolves fastapi/httpx/pydantic/etc. on every rebuild —
a rebuild after an upstream release silently changes the deployed stack, and
"rebuilding the image is part of deploying any change" (CLAUDE.md), so this
happens often.

**Change.** Export the lock at build time
(`uv export --no-dev > requirements.lock`, checked in, regenerated when the
lock changes) and `pip install --no-cache-dir -r requirements.lock -e .` in
the Dockerfile. No dependency changes — the same versions the tests run
against are the versions deployed.

### 5.2 One retry for transient LLM transport failures (new)

A single connect-error/timeout retry (100 ms jitter) in `LLMClient._post` for
*transport-level* failures only — never on HTTP status errors, never on the
embed call inside the 2 s retrieval deadline (that path fails fast to its
existing `degraded_retrieval` handler). The agent loop and worker already
retry at job level; this only smooths tailnet blips on interactive chat, where
a job-level retry does not exist and the user sees the failure directly.

### 5.3 Events-table growth policy (new) **[operator decision — flag only]**

`events` is append-only and unbounded, and it is load-bearing for audit,
gates, and Phase 9 evidence. No pruning is proposed now. The flag: before the
table reaches a size that makes `.backup` and restore drills slow
(Workstream B's 26-hour freshness check is the canary), decide an archival
(not deletion) policy — e.g. yearly export of events older than N months into
an attached archive DB, with the export recorded as an operator ceremony.
Nothing in this plan implements it; it goes on the risk register with a
revisit condition instead of being invented ad hoc later.

### 5.4 WAL size guard (new, tiny)

`check.sh` (deploy repo) gains one line alerting when `harness.db-wal` exceeds
a threshold (e.g. 64 MiB) — a stuck reader holding back checkpoints is
currently invisible until disk or latency notices. Read-only ops change;
no harness code.

---

## Sequencing

| Order | Items | Rationale |
|---|---|---|
| 1 | 2.1 + 2.2 + 2.5 | Smallest diffs, immediately improve every future diagnosis; everything later benefits |
| 2 | 1.2, 1.3 | Independent, small, test-first |
| 3 | 1.1 + 3.2 (one change) | Same files; the security fix rides the client refactor |
| 4 | 3.1, 3.4 | Perf items with clear regression suites |
| 5 | 2.3 + 2.4 + 5.4 | Health/queue visibility, builds on 2.2's counters |
| 6 | 5.1, 5.2 | Deploy reproducibility; interactive retry |
| 7 | 4.1 + 4.2 | After the operator decision lands |

Each numbered order-step is one commit (or one small stack) with its relevant
tests; the full `pytest -q` + `ruff check .` + `ruff format --check .` +
gate-report regeneration ceremony runs once, when this accumulates into the
next `v0.1.x` patch/minor bump. 5.3 produces only a `RISKS.md` row.

## Explicitly out of scope

- Any Phase 9 M36/M37 work, any dormant-switch flip, any threshold
  confirmation — all gated elsewhere and untouched here.
- Auth for the localhost API (accepted single-operator trust model).
- Store-layer connection pooling (3.3: measure, don't build).
- Event pruning (5.3: flag, don't build).
