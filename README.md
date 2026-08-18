# Local Assistant Harness

A local-first personal assistant with durable SQLite memory, hybrid FTS/vector retrieval, bounded
agent tasks, rolling session summaries, and a reviewable core digest. The runtime is single-user
and uses existing llama.cpp servers for generation and embeddings.

## Requirements

- Python 3.12
- A llama.cpp build providing `llama-server`
- One generation GGUF and one embedding GGUF

Install the allowlisted Python dependencies in a virtual environment:

```bash
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
```

## Start llama.cpp

Start the generation server on localhost:

```bash
llama-server \
  --model /path/to/generation-model.gguf \
  --host 127.0.0.1 \
  --port 11434 \
  --n-gpu-layers 999
```

Start a separate small CPU embedding server:

```bash
llama-server \
  --model /path/to/embedding-model.gguf \
  --host 127.0.0.1 \
  --port 11435 \
  --embedding \
  --pooling mean \
  --n-gpu-layers 0
```

The embedding model's output dimension must match `[embeddings].dimension` in `config.toml`.

## Run the service

```bash
uvicorn harness.api.app:app --host 127.0.0.1 --port 8321
```

The default configuration binds locally without authentication. If `[server].host` is changed from
`127.0.0.1`, set the environment variable named by `server.bearer_token_env` before startup:

```bash
export HARNESS_TOKEN='choose-a-local-secret'
```

Never put the token itself in `config.toml`.

For symptom-oriented triage of the API, worker, jobs, tasks, memory, tools,
MCP, schedules, ingestion, SQLite, and adjacent services, see the
[debugging guide](docs/operations/DEBUGGING.md).

### Split client/server deployment

The committed configuration runs this way: the harness container, both llama.cpp
servers, and all state live on peter-sys, while the `nous` shell runs on the
MacBook and reaches the API over the tailnet. `[server].host` is the tailnet name
of peter-sys, so `docker-compose.yml` binds uvicorn to that host's Tailscale
address (overriding the image's loopback default) and `HARNESS_TOKEN` must be
exported on both machines — on peter-sys before `docker compose up -d`, and on
the MacBook before running any CLI. The CLIs need only this repository, its
virtualenv, and `config.toml`; no database or workspace is read locally.

On the MacBook the `nous` command is a small launcher on `PATH`
(`~/.local/bin/nous`) that execs the virtualenv's entry point with `NOUS_CONFIG`
pointed at this repository's `config.toml` — so it runs from any directory — and
loads `HARNESS_TOKEN` from the login keychain item `nous-harness/api-bearer`
rather than a shell rc, keeping the token out of every process's environment. An
already-exported `HARNESS_TOKEN` takes precedence. Copy that same value to
peter-sys once:

```bash
security find-generic-password -s "nous-harness/api-bearer" -w | pbcopy
```

## Use the CLIs

Interactive chat:

```bash
python -m harness.cli.chat
```

Memory and core-digest management:

```bash
python -m harness.cli.memory --help
python -m harness.cli.memory list
python -m harness.cli.memory search timezone
python -m harness.cli.memory provenance mem_1234abcd
python -m harness.cli.memory core-pending
```

Durable-memory extraction runs asynchronously after every persisted user-authored interaction:
chat messages, natural-language task goals, and replies to task questions. Direct statements retain
explicit user trust. Facts that are only presupposed by a request or question (for example, “book
my therapy session with Dr. Lee”) are stored at inferred trust and cannot override an explicit user
fact. One-off task mechanics are not treated as durable profile facts, and generated scheduled-task
goals or raw tool/calendar observations do not enter this path. Obvious medical, mental-health,
financial, intimate, and authentication facts are stored as sensitive; they are eligible for recall
only when the current request explicitly names a sensitive topic.

Successful allowlisted Google Calendar `create_event`, `get_event`, and `update_event` actions also
produce deterministic cross-session artifact memory when `[artifact_memory].enabled = true`. The
worker projects only the provider event identity, title, exact bounds, location, and status from the
durable receipt; it never asks a model to interpret Calendar text. Human-readable recall is labeled
`[tool:gcal]`, while the provider ID and timestamps are supplied in a separate data-only reference
block. Updates supersede the prior observation, events expire after their end plus the configured
retention window, and deleting the memory disables recreation from later observations. Arbitrary
assistant answers and unknown tool output remain in operational history and are not promoted into
trusted memory. Inspect the complete action/event links with the `provenance` command above.

A completed task's answer can also yield verified claims when
`[artifact_memory].answer_distillation_enabled = true` (off by default). The model proposes a subject
key plus a citation — an action, a receipt field path, and that field's value — under a schema with
no free-text field; the harness parses the claimed value by the field's type, compares it against the
normalized receipt field, and renders the stored memory from the verified field rather than from
anything the model wrote. Dates compare as instants, so an equivalent offset verifies and a different
one does not. Only numbers, booleans, and timestamps are citable, so attacker-controlled strings in a
search or fetch receipt cannot ride a claim into memory. Claims are stored as `assistant_claim`, the
lowest trust rank, and can never supersede a user statement or tool observation. While
`answer_distillation_shadow` stays true the pipeline verifies and records `answer_claim_shadow`
events without writing memory, which is how precision is reviewed before enabling writes. An operator
can promote a claim to a user statement with `POST /memory/{memory_id}/confirm`; that surface refuses
tool-execution contexts, so the assistant cannot confirm its own claim.

Bounded agent tasks are disabled by the code default. This repository's deployment `config.toml`
currently enables them for the live Phase 3→4 measurement window; otherwise set
`agent.enabled = true`, restart the service, and open the interactive agent shell:

```bash
nous
```

`nous shell` remains an explicit alias. The shell accepts natural-language tasks one after another
and renders a conversational result alongside concise plan progress, relevant-memory use, readable
tool activity, questions, and approval gates. Approval gates use ↑/↓ to select an action and Enter
to confirm it, with the safe “keep waiting” choice selected by default. Transient work states animate
in place instead of filling the transcript. One task session is created lazily and reused for the
life of the shell, giving referential follow-ups bounded access to prior terminal tasks. Slash
commands provide durable task control:

```text
/new
/tasks
/watch task_1234abcd
/cancel task_1234abcd
/help
/quit
```

For a single Codex-style run, or to reattach from another terminal:

```bash
nous run "Read notes/today.txt and write a summary to out.txt"
nous watch task_1234abcd
```

The original script-friendly commands continue to return JSON:

```bash
nous create "Read notes/today.txt and write a summary to out.txt"
nous list
nous status task_1234abcd
nous confirm task_1234abcd action_1234abcd
nous reply task_1234abcd "Use the shorter format"
nous cancel task_1234abcd
```

Pressing Ctrl-C during an interactive run offers to cancel or safely detach. Detaching never loses
progress: the task continues durably and can be resumed with `watch`. File contents are not printed
in tool activity or confirmation summaries. The equivalent module invocation remains available as
`python -m harness.cli.task`.

Tasks have snapshotted step, tool-call, failure, revision, and deadline budgets. They checkpoint
durably and resume after restart. Planning and decision calls retrieve semantic memories relevant to
the task goal, independently of whether the task is attached to a chat session. The local agent tools
can list directories, inspect file metadata, read and search text files, calculate bounded arithmetic,
and report local or UTC time. Every chat, planning call, and agent decision also receives an
authoritative runtime-clock block containing the local date, weekday, year, UTC instant, and IANA
timezone. Relative calendar years outside the current/next-year window are denied unless the user
gave an absolute year, and same-session follow-ups receive bounded prior action references so they
can reuse calendar event IDs and exact timestamps instead of searching a guessed date range. The
weekday resolver accepts that IANA timezone and preserves wall-clock time across daylight-saving
changes. The Compose deployment pins local wall-clock time to `America/New_York`; change its `TZ`
environment value if the operator moves timezones. `write_file`
can create files under `[workspace].root`; overwriting an existing file pauses for confirmation bound
to that exact action and arguments. Absolute paths, parent traversal, symlinks, file deletion,
command execution, and writes outside the workspace remain denied.

## External tools, egress, and credentials

External access ships disabled. To opt in, set exact HTTPS hostnames and restart the process:

```toml
[egress]
enabled = true
max_observation_redactions = 10
allowed_hosts = ["nous-search.example.workers.dev", "reminders.example.com"]

[providers]
search_host = "nous-search.example.workers.dev"
reminder_host = "reminders.example.com"
```

Host matching is exact: wildcards, subdomain inheritance, redirects, HTTP, and private, loopback,
or link-local resolutions are denied. Each provider host must also be present in `allowed_hosts`;
`web_fetch` may contact any exact host in that list. Empty provider fields retain the original
first-host behavior during migration, but production deployments should configure both explicitly.
Changing either section always requires a restart.

The configured provider contract is intentionally small: search uses `GET /search?q=...`; reminder
creation uses `POST /reminders` with an `Idempotency-Key` header; reconciliation uses
`GET /reminders/by-idempotency/<key>`. Authenticated calls send the matching Keychain value as a
Bearer token. The provider or a local adapter at the allowed host must implement those endpoints.

The checked-in Cloudflare Worker implements the search endpoint and keeps the Brave API key outside
Nous. Its tests, secret setup, deployment, and health-check commands are in
[`deploy/cloudflare-search-worker/README.md`](deploy/cloudflare-search-worker/README.md). Vikunja and
the reminder adapter remain tailnet-only through Tailscale Serve; they do not require Cloudflare
Tunnel. Search result URLs are normalized to public HTTP(S) origins and paths with query strings and
fragments removed. Tool observations replace matched secret spans with `[REDACTED]`, emit only the
count and pattern names, and are scanned again; a remaining match or more than
`max_observation_redactions` replacements fails with `secret_detected`.

`web_search` and `create_reminder` read credentials only at execution time from the macOS Keychain.
Create the items under `<credentials.keychain_service_prefix>/<tool_id>` (the default prefix is
`nous-harness`):

```zsh
read -r -s "TOKEN?Web-search bearer token: "
printf '\n'
/usr/bin/security add-generic-password -U -a "$USER" \
  -s "nous-harness/web_search" -w "$TOKEN"
unset TOKEN

read -r -s "TOKEN?Reminder-adapter bearer token: "
printf '\n'
/usr/bin/security add-generic-password -U -a "$USER" \
  -s "nous-harness/create_reminder" -w "$TOKEN"
unset TOKEN
```

Credential values never enter prompts, events, observations, receipts, memory, or logs. Every
external dispatch first writes its provider, exact host, and outbound data categories to SQLite.
`create_reminder` then pauses for approval bound to both its exact arguments and that durable
disclosure. Its idempotency key is reconciled with the provider before any retry. The production
registry has no email, messaging, calendar-event, publishing, payment, account, or fire-and-forget
tool.

## MCP servers

The general MCP client also ships dormant. Enable its operator surface and restart Nous before
attaching anything:

```toml
[mcp]
enabled = true
default_timeout_s = 30.0
default_output_limit_bytes = 200000
max_tools_per_server = 64
description_max_chars = 500
schema_max_bytes = 16384
```

Only the authenticated operator CLI can change the server registry. HTTP servers require one exact
HTTPS URL; the MCP host partition updates at runtime but retains the same no-wildcard, no-redirect,
DNS-resolution, and private-address denials as first-party egress:

```bash
python -m harness.cli.mcp add docs \
  --url https://docs-mcp.example.com/mcp \
  --purpose "Search the operator-approved documentation corpus"
python -m harness.cli.mcp enable docs
python -m harness.cli.mcp list
python -m harness.cli.mcp test docs
```

Stdio servers require an absolute executable path, are launched directly without a shell or parent
environment, and run as the Nous OS user. Vet the binary before attaching it:

```bash
python -m harness.cli.mcp add localdocs \
  --command /opt/localdocs/bin/server \
  --arg=--stdio \
  --purpose "Read the operator-approved local documentation index"
python -m harness.cli.mcp enable localdocs
```

### Firecrawl and Exa bridges

The image includes two audited stdlib-only bridges. They are not registered
automatically and add no server rows on upgrade:

- `firecrawl_bridge.py`: `scrape` and metadata-only `search` against one
  self-hosted Firecrawl origin.
- `exa_bridge.py`: metadata-only `search` and capped `get_contents` against
  one Exa origin.

Both refuse redirects, accept no upstream base credentials, project only the
planned fields, redact `MCP_CREDENTIAL` if an upstream response repeats it, and
cap content at 200,000 bytes before the MCP gateway applies its own cap. Page
URLs are validated as public HTTP(S) targets; literal localhost and non-global
IP targets are denied. DNS-level and redirect SSRF containment must still be
provided by the Firecrawl deployment.

Do not attach Firecrawl until its separate containers use an isolated network,
its API binds only to host `127.0.0.1`, and recorded probes prove that
localhost, tailnet, and private-address fetches fail while a public fetch
succeeds. After that ceremony, rebuild/restart Nous and attach the baked bridge:

```bash
python -m harness.cli.mcp add firecrawl \
  --command /usr/local/bin/python3.12 \
  --arg=/app/servers/firecrawl_bridge.py \
  --arg=--base \
  --arg=http://127.0.0.1:3002 \
  --purpose "JS-rendered page fetch and site search via self-hosted Firecrawl; content returns as capped untrusted observations."
python -m harness.cli.mcp enable firecrawl
python -m harness.cli.mcp test firecrawl
```

For Exa, first place its API key in the configured credential store under a
reference such as `exa-api-key` (the established Bitwarden-to-root-only-file
workflow may materialize it without printing it), then attach the bridge. The
credential reference—not its value—is the only value stored in SQLite:

```bash
python -m harness.cli.mcp add exa \
  --command /usr/local/bin/python3.12 \
  --arg=/app/servers/exa_bridge.py \
  --arg=--base \
  --arg=https://api.exa.ai \
  --credential-ref exa-api-key \
  --purpose "Semantic web search trial against ratified web_search; keep/drop by comparison protocol in DECISIONS."
python -m harness.cli.mcp enable exa
python -m harness.cli.mcp test exa
```

All four tools retain the MCP default of confirmation required. Firecrawl
`crawl`/`map`/`extract` and Exa `find_similar`/research are intentionally absent.
Fetched results remain transient task observations unless a separately
ratified Phase 7 source processes the durable action receipt.

### Google Calendar bridge

The image also includes `gcal_bridge.py`, a dormant stdlib-only bridge for the
operator's primary Google Calendar. It exposes exactly `list_events`,
`get_event`, `create_event`, and `update_event`. There is no delete, attendee,
conference, visibility, calendar-selection, or URL input. Every write pins
`sendUpdates=none`, so the bridge cannot send attendee notifications.

Create an OAuth grant in the operator's own Google Cloud project with exactly
`https://www.googleapis.com/auth/calendar.events`, verify that the consent app
is not left in a token-expiring Testing state, and place this JSON value in the
root-only credential store as `gcal-oauth` without printing it:

```json
{"client_id":"...","client_secret":"...","refresh_token":"..."}
```

Live attachment requires its separately directed ceremony and containment
scan; the implementation commit does not create a server row. The ceremony's
registration and policy commands are:

```bash
python -m harness.cli.mcp add gcal \
  --command /usr/local/bin/python3.12 \
  --arg=/app/servers/gcal_bridge.py \
  --arg=--api-base \
  --arg=https://www.googleapis.com \
  --arg=--token-base \
  --arg=https://oauth2.googleapis.com \
  --arg=--calendar \
  --arg=primary \
  --credential-ref gcal-oauth \
  --purpose "Confirmed reads and attendee-free writes on the operator's primary Google Calendar."
python -m harness.cli.mcp enable gcal
python -m harness.cli.mcp test gcal
python -m harness.cli.mcp policy gcal list_events \
  --data-category "query time range"
python -m harness.cli.mcp policy gcal get_event \
  --data-category "event ID"
python -m harness.cli.mcp policy gcal create_event \
  --receipt verifiable \
  --verify-tool get_event \
  --verify-key-param event_id \
  --data-category "event title, times, description, location"
python -m harness.cli.mcp policy gcal update_event \
  --data-category "event title, times, description, location"
```

All four tools remain confirmation-always. For `create_event`, Nous derives a
lowercase base32hex provider ID from the durable action idempotency key before
the action is persisted and shown for confirmation. The ID is therefore stable
for recovery and covered by the confirmed argument hash; `get_event` reconciles
that exact value. If Google reports a duplicate insert, the bridge accepts it as
an idempotent replay only after fetching the event and matching the requested
fields; a mismatch is an `event_id_collision`. `update_event` remains
transactional because a lookup cannot prove which patch produced the current
state. Access tokens are refreshed at call time, cached only in bridge memory,
and refreshed once after a 401; credential fields and derived access tokens are
redacted from successful results and errors.

Discovered tools appear as `mcp.<server>.<tool>` and default to external, always-confirmed,
transactional actions. Server annotations never relax policy. An operator may relax a specific
tool only after reviewing its definition; verifiable overrides must name a same-server lookup tool
and lookup-key parameter. If the confirmed write arguments contain a field with that name, Nous
reuses its exact value; otherwise it supplies the action's internal idempotency key:

```bash
python -m harness.cli.mcp policy docs search --confirmation not_required
python -m harness.cli.mcp policy docs create \
  --receipt verifiable --verify-tool lookup --verify-key-param idempotency_key
python -m harness.cli.mcp ack docs search
```

Definition drift automatically restores deny-biased defaults until the new snapshot is reviewed and
acknowledged. Use `--credential-ref NAME` when adding a server; `NAME` identifies an existing
Keychain or root-only file credential and never carries its value. Disable or remove a server to
close its session, terminate its stdio process group, unregister all of its tools, and fail any
in-flight action closed:

```bash
python -m harness.cli.mcp disable docs
python -m harness.cli.mcp remove docs
```

## Scheduled tasks

Scheduled task origination ships dormant and contains no templates or schedules. To use the
operator surface, enable it and restart Nous:

```toml
[schedules]
enabled = true
max_fires_per_day = 12
catch_up_grace_s = 3600
default_task_deadline_s = 3600
```

Create an operator-ratified template, then bind it to a five-field UTC cron cadence:

```bash
python -m harness.cli.schedule template-add daily-digest \
  --goal "Review today's notes and produce the digest for {date}" \
  --purpose "Daily local read-and-report review" \
  --budget max_steps=8
python -m harness.cli.schedule template-list

python -m harness.cli.schedule schedule-add template_1234abcd \
  --cron "0 9 * * *" --enable
python -m harness.cli.schedule schedule-list
```

Cron supports numeric values, `*`, comma lists, and `/` steps in minute, hour, day-of-month, month,
and day-of-week fields. Day-of-week uses `0` for Sunday. `{date}` and `{yesterday}` are the only
placeholders; they expand from the scheduled UTC fire time, including during catch-up. Unknown
braces remain literal.

Each fire creates an ordinary bounded task with `origin=schedule:<schedule_id>`, visible through
`nous status`, `nous list`, and the task API. Scheduling grants no tool or action authority. A
confirmation-gated action parks in `waiting_for_user` until the operator confirms that exact action;
there are no standing or automatic confirmations. Overlap is skipped, catch-up is limited to one
fire per schedule within the grace period, and the global daily cap defaults to 12. Parked and
terminal scheduled tasks emit one metadata-only relay notice (`task <template> awaiting input` or
`task <template> finished`); task goals, results, tool arguments, and receipts are excluded. The
included reminder adapter reads these events from the shared database through a read-only volume,
reconstructs the fixed text, and delivers them through its existing durable ntfy push ledger.

Disable or remove schedules before retiring their template:

```bash
python -m harness.cli.schedule schedule-disable schedule_1234abcd
python -m harness.cli.schedule schedule-remove schedule_1234abcd
python -m harness.cli.schedule template-remove template_1234abcd
```

## Passive ingestion and review

Ingestion ships dormant with zero sources. Before enabling a production source,
record the encrypted-backup/restore evidence required by the sensitivity risk
row, or an explicit local-only exception. Then enable the bounded pipeline and
restart Nous:

```toml
[ingest]
enabled = true
max_items_per_run = 50
max_new_memories_per_run = 20
default_sensitivity = "personal"
```

An ingestion source is an operator record with a purpose. It binds either an
already-attached MCP server or one exact allowlisted HTTPS `web_fetch` URL and
may reference a Phase 6 schedule for polling cadence:

```bash
python -m harness.cli.ingest source-add calendar \
  --transport mcp \
  --ref calendar-server \
  --purpose "Read my chosen calendar metadata" \
  --tool list_events \
  --schedule schedule_1234abcd

python -m harness.cli.ingest source-add arxiv \
  --transport web_fetch \
  --ref https://feeds.example/arxiv \
  --purpose "Read selected arXiv feed entries" \
  --sensitivity public

python -m harness.cli.ingest source-list
```

An MCP source must explicitly name each admitted tool with a repeatable
`--tool`; other tools on the same server cannot enter ingestion. A completed
source action may return a JSON object containing `items`, where each item has
string fields `external_ref`, `content`, and `seen_at`. Deterministic adapters
also project `mcp.exa.get_contents` and `mcp.firecrawl.scrape` into a bounded
12,000-character document excerpt; `mcp.exa.search` and
`mcp.firecrawl.search` into per-result public document metadata; and
`mcp.gcal.list_events` into per-event `external_calendar` items. Calendar
`get_event`/write results remain on the verified artifact-memory path. Status
tools, unknown tools, malformed receipts, search rows without public URLs, and
Calendar rows without stable event IDs produce no ingestion item. The pipeline
consumes only the durable action receipt; it cannot be called with free-standing
content, and there is no watcher, daemon, webhook, or push ingestion path.

For the attached document tools, register narrowly:

```bash
python -m harness.cli.ingest source-add exa-documents \
  --transport mcp \
  --ref exa \
  --purpose "Read public search metadata and documents I explicitly ask Exa to access" \
  --tool search \
  --tool get_contents \
  --sensitivity public

python -m harness.cli.ingest source-add firecrawl-documents \
  --transport mcp \
  --ref firecrawl \
  --purpose "Read public search metadata and pages I explicitly ask Firecrawl to access" \
  --tool search \
  --tool scrape \
  --sensitivity public

python -m harness.cli.ingest source-add calendar-events \
  --transport mcp \
  --ref gcal \
  --purpose "Read events I explicitly ask Google Calendar to list" \
  --tool list_events \
  --sensitivity personal

python -m harness.cli.ingest source-tools exa-documents \
  --tool search \
  --tool get_contents \
  --purpose "Read public search metadata and documents I explicitly ask Exa to access"
```

Every external memory is fixed at inferred confidence, linked to its source
item, ranked below confirmed observations and above system inference, and
injected with a label such as `[calendar]` or `[feed:arxiv]`. Contradictions are
non-injectable until reviewed, and external facts never enter core memory
without an explicit review resolution:

```bash
python -m harness.cli.ingest review-list
python -m harness.cli.ingest review-resolve review_1234abcd --resolution dismissed
python -m harness.cli.ingest review-resolve review_1234abcd --resolution superseded
python -m harness.cli.ingest review-resolve review_1234abcd --resolution promoted
python -m harness.cli.ingest review-resolve review_1234abcd --resolution tombstoned
```

`superseded` applies to contradictions and creates a human-authored replacement;
`promoted` applies to core/sensitivity reviews. Resolution and its memory/core
mutation commit atomically. Disable a source to stop future receipt matching:

```bash
python -m harness.cli.ingest source-disable ingsrc_1234abcd
```

## Test

The suite is fully offline and uses the deterministic fake LLM. Scope the run
to the change you are making:

- **Day-to-day** (feature change, bug fix, refactor): run only the tests
  covering the affected behavior, plus lint on the touched files.

  ```bash
  pytest -q path/to/test_file.py      # or: pytest -q -k <expr>
  ruff check .
  ```

- **Version updates** (a `pyproject.toml` version bump, and the milestone /
  phase-gate ceremonies that accompany one): run the full offline suite.

  ```bash
  pytest -q
  ruff check .
  ruff format --check .
  ```

  See `CLAUDE.md` → *Versioning* for what constitutes a version update.

Run the optional live smoke against the configured llama.cpp servers:

```bash
pytest -q -m live
```

Build an agent gate report from JSONL scenario measurements:

```bash
python -m harness.eval.agent_gates measurements.jsonl \
  --output data/phase3_agent_report.json
```

Build the Phase 4 external posture report:

```bash
python -m harness.eval.external_gates tests/fixtures/phase4_scenarios.jsonl \
  --database harness.db \
  --output PHASE4_GATES.md \
  --json-report data/phase4_external_report.json
```

Build the Phase 5 MCP posture report:

```bash
python -m harness.eval.mcp_gates tests/fixtures/phase5_scenarios.jsonl \
  --database harness.db \
  --output PHASE5_GATES.md \
  --json-report data/phase5_mcp_report.json
```

Build the Phase 6 scheduled-origination posture report:

```bash
python -m harness.eval.schedule_gates tests/fixtures/phase6_scenarios.jsonl \
  --output PHASE6_GATES.md \
  --json-report data/phase6_schedule_report.json
```

Build the Phase 7 ingestion posture report:

```bash
python -m harness.eval.ingest_gates tests/fixtures/phase7_scenarios.jsonl \
  --database harness.db \
  --output PHASE7_GATES.md \
  --json-report data/phase7_ingest_report.json
```

## Golden memory evaluation

Run the 50-fact deterministic retrieval golden set and write a JSON report:

```bash
python -m tests.evals.retrieval.runner \
  --facts tests/evals/retrieval/facts.jsonl \
  --report golden-report.json \
  --database golden.db
```

The generated database and report are local evaluation artifacts and should not be committed.

## HTTP surface

- `POST /chat`
- `POST /task-session`
- `POST /task`; `GET /task/{id}`; `GET /tasks?status=`
- `POST /task/{id}/confirm`, `/reply`, `/cancel`
- `GET /health`
- `GET`, `POST`, `PATCH`, `DELETE /memory`; `GET /memory/{id}/provenance`
- `GET`, `PUT /core-memory`
- `GET /core-memory/pending`
- `POST /core-memory/approve`
- `GET`, `POST /mcp/servers`; `DELETE /mcp/servers/{name}`
- `POST /mcp/servers/{name}/enable`, `/disable`, `/test`, `/ack/{tool}`
- `PUT /mcp/servers/{name}/policy/{tool}`
- `GET`, `POST /template`; `DELETE /template/{id}`
- `GET`, `POST /schedule`; `DELETE /schedule/{id}`
- `POST /schedule/{id}/enable`, `/disable`
- `GET`, `POST /ingest/source`; `POST /ingest/source/{id}/disable`
- `GET /ingest/review`; `POST /ingest/review/{id}/resolve`

### The `x-nous-tool-execution` header

Every state-changing endpoint that a tool must never reach — all `/memory` and
`/core-memory` mutations, `/task/{id}/confirm`, the partition, digest, grant,
MCP, schedule and ingest operator surfaces — returns `403` when a request
carries `x-nous-tool-execution`. Any component that makes an HTTP call to this
API *on behalf of a tool execution* MUST attach the header, and nothing in
`harness/` or `servers/` does so today.

What actually keeps a tool off this API is a stack of three, none of which is
the header. The egress executor denies private, loopback and link-local
addresses and now pins the connection to the address it vetted, so a tool
cannot reach `127.0.0.1` by allowlisting a name that later resolves there.
Egress requires `https`, while the API speaks plain HTTP — which matters more
since the API moved onto the tailnet interface, because
`peter-sys.tail8078de.ts.net` *is* an allowlisted egress host (the reminder
adapter lives there) and `100.64.0.0/10` is not a private range. And since that
move, every route including `/health` requires the bearer token. The header is
defence in depth behind all of it, kept in place so the guard already exists if
a tool-originated local call is ever added.

All memory, event, session, task, plan, action, external-call disclosure, checkpoint, core, and job
state lives in one SQLite database. File tools are restricted to `[workspace].root`; all network
access is mediated by exact-host egress policy and durable action records; only the separate
operator-managed MCP host partition is runtime-mutable.
