# M4 Implementation: Memory Store, Extraction, and Idle Worker

## Purpose

Milestone M4 adds the durable semantic-memory write path. It converts committed conversation turns
into provenance-backed memory candidates, applies deterministic safety and trust policy, persists
accepted memories transactionally, and schedules later embedding work through an idle-gated
background worker.

The implementation follows `BUILD_SPEC.md` while deliberately stopping before M5 retrieval and M6
user-facing memory management. It was committed as:

```text
ab6c5cc M4: memory extraction and idle worker
```

## Summary of Changes

### Memory persistence

The new `harness/store/memories.py` module is the only SQLite boundary for semantic-memory writes.
It defines typed `Memory` and `WriteResult` records and provides operations for:

- loading a memory by ID;
- listing currently valid, non-tombstoned memories;
- searching current rows through FTS5 for storage verification;
- recording a source-span tombstone; and
- writing, superseding, rejecting, or deduplicating a candidate.

Every accepted record stores the provenance fields required by the schema:

- `subject_key`;
- normalized value;
- semantic type;
- source type and source event;
- verbatim source span;
- explicit or inferred confidence;
- temporal validity;
- supersession link;
- user-pin state; and
- creation timestamp.

Memory IDs use the required `mem_<8 hex chars>` format, and all times use the shared UTC ISO-8601
helper.

### Atomic supersession

`write_candidate()` owns the complete supersession decision and transaction. When a valid current
record already has the same subject key, an allowed replacement performs these operations together:

1. Sets the old memory's `valid_until` timestamp.
2. Deletes the old vector row when `memories_vec` exists.
3. Inserts the new memory with `supersedes` pointing to the old ID.
4. Updates FTS through the migration's memory triggers.
5. Appends the `memory_superseded` audit event.
6. Enqueues the new memory's `embed` job.

Any exception rolls back all six effects. The acceptance test injects a failure after the old row
and vector entry have been changed but before the replacement is written. Reopening the state shows
the original memory still current, its vector row restored, no new FTS result, and no additional
embedding job. The same test then performs a successful supersession and proves the inverse state.

A first write follows the same transactional pattern without an old row: memory insertion,
`memory_written` event, and embedding enqueue either all commit or all roll back.

### FTS and vector behavior

The existing migration triggers keep `memories_fts` synchronized with inserted and updated memory
rows. M4's FTS helper joins results back to `memories` and filters out superseded and tombstoned
records, so only currently valid memory IDs are returned.

The sqlite-vec virtual table is intentionally created in M5, as required by the milestone plan.
M4 nevertheless implements the mandatory supersession cleanup: if `memories_vec` exists, the old
row is deleted inside the supersession transaction. This behavior is tested with a compatible
temporary table so both commit and rollback semantics are covered before M5 wires the real virtual
table.

### Tombstone suppression

Tombstones use the composite key required by the schema:

```text
(subject_key, sha256(source_span))
```

`record_tombstone()` stores that durable suppression key without retaining another copy of the
deleted content. Candidate writes calculate the same UTF-8 SHA-256 digest and check for a matching
tombstone inside the write transaction.

Keeping the final tombstone check inside the transaction avoids a check-then-write race: deletion
cannot occur between a successful lookup and memory insertion. A matching candidate returns the
`tombstoned` status, creates no memory or event, and enqueues no embedding job.

M4 exposes tombstone recording to exercise non-resurrection behavior. The complete user-facing
deletion operation—content erasure, FTS and vector deletion, deletion event, and CLI/API wiring—
remains assigned to M6.

### Trust-aware contradiction handling

The store applies the source trust order used throughout the design:

```text
user_statement > tool_observation > system_inference > assistant_claim
```

A newer candidate may supersede a current row only when its trust tier is equal or higher. A
lower-trust candidate leaves the current row untouched and appends one `memory_conflict` event with
the subject, existing memory ID, and safe reason code `higher_trust_existing`.

A memory with `pinned_by_user=1` cannot be superseded automatically at any trust tier. The same
conflict path uses the reason `pinned_existing`.

Conflict events contain no candidate value or source span. This records the decision without
copying potentially sensitive or untrusted candidate text into the audit log.

### Idempotent duplicate handling

An exact current duplicate—same subject, value, source span, and source type—is treated as an
idempotent no-op. It does not create another memory, event, or embedding job.

This matters because extraction processes multiple candidates as individual durable writes. If a
worker fails after writing one candidate and later retries the committed turn, the already-written
candidate will not create a self-supersession chain.

## Extraction Pipeline

### Schema-constrained model call

The new `harness/memory/extraction.py` module defines the `memory_extraction` JSON schema. The model
must return an object containing a `memories` array whose items provide:

- `subject_key`;
- `value`;
- `type`, constrained to `semantic`;
- `confidence`, constrained to `explicit` or `inferred`; and
- `source_span`.

Extraction calls `llm.chat_structured()` and therefore uses the llama.cpp
`response_format: json_schema` path. It never searches free-form text for JSON.

The system message is the verbatim extraction contract from design section 18.2:

```text
Extract durable memories from the committed turn. For each candidate,
provide: subject_key, value, source span (verbatim), and type.
Store only explicit preferences, stable facts, decisions, commitments,
and corrections. Do not store guesses, transient statements, secrets,
or claims that originate from the assistant rather than the user.
Return only data matching the extraction schema.
```

The model receives both halves of the committed pair, labeled as user and assistant turns. The
assistant half provides conversational context but cannot become user-statement provenance.

### Committed turn loading

`harness/store/sessions.py` now provides `get_turn_pair()`. It loads both requested rows from the
store and verifies that they:

- belong to the expected session;
- have the requested IDs;
- have user and assistant roles in that order; and
- have consecutive sequence numbers.

This prevents a malformed or stale job payload from combining unrelated rows into extraction
provenance.

Turn-commit job payloads now include the `turn_committed` source event ID and trace ID in addition
to the session and turn IDs. Extracted records can therefore point back to the synchronous event
that made their source turn durable.

### Deterministic candidate processing

Each returned candidate goes through the normative policy sequence:

1. Validate the candidate's required strings and enum values.
2. Require `source_span` to be a byte-exact substring of the user turn.
3. Scan for secrets and credentials.
4. Check the tombstone key.
5. Apply duplicate, pin, trust, write, or supersession policy.
6. Enqueue an embedding job for each accepted memory.

Non-verbatim candidates are rejected before any secret or storage lookup. A source span found only
in the assistant reply is also rejected, preventing prior assistant claims from silently becoming
user facts.

The extraction result reports counts for written, superseded, conflicted, invalid, non-verbatim,
secret-rejected, and tombstone-rejected candidates. It does not include candidate text.

### Explicit and inferred sourcing

An `explicit` candidate is stored as `source_type="user_statement"`. An `inferred` candidate is
stored as `source_type="system_inference"`, even though it still requires a verbatim user source
span.

This distinction prevents normalized model inference from receiving explicit-user trust. As a
result, an inferred candidate cannot replace a current explicit user statement; it produces a
`memory_conflict` event instead.

## Secret Detection

The new `harness/memory/secrets.py` module performs deterministic detection without additional
dependencies. `check()` returns only a `SecretMatch` pattern name, never the matching value.

Named patterns cover:

- AWS `AKIA` and `ASIA` access-key IDs;
- common AWS access-key assignments;
- RSA, EC, OpenSSH, DSA, encrypted, generic, and PGP private-key headers;
- JWT shapes;
- bearer token shapes;
- `password=...` assignments; and
- tokens of at least 20 characters whose Shannon entropy exceeds 4.5 bits per character.

Extraction scans the candidate value, source span, and subject key. Scanning metadata as well as
content prevents a malformed model response from moving a credential into `subject_key` to bypass
the value check.

When any field matches:

- the candidate is not written;
- no embedding job is created;
- a single `secret_rejected` event is appended; and
- the event payload is exactly `{ "pattern": "<name>" }`.

Neither the secret, candidate value, subject key, nor source span is included in the event.

## Job Store

The new `harness/store/jobs.py` module centralizes all SQLite job-queue access. It defines the typed
`Job` record and operations for:

- enqueueing inside an existing transaction;
- standalone enqueueing;
- listing jobs;
- atomically claiming the next eligible job;
- completing a job;
- failing and retrying a job;
- returning an interrupted job to the queue; and
- recovering jobs left in `running` state by a prior process interruption.

`claim_next()` considers only queued jobs whose `run_after` is absent or has passed. It orders by
priority, creation time, and ID, then changes the selected row to `running` and increments attempts
inside the same transaction.

The turn-commit transaction now uses `enqueue_in_transaction()` instead of duplicating job SQL.
This preserves the original M1 contract while adding the source event and trace fields needed by
the worker.

Memory writes use the same primitive to enqueue `embed` work atomically. M4's worker does not claim
those jobs; M5 adds embedding execution.

### Retry and dead-job behavior

When extraction raises, the job store compares its claimed attempt count with `max_attempts`:

- below the limit, the job returns to `queued` and emits `job_failed`;
- at the limit, the job becomes `dead` and emits `job_dead`.

The events contain only the job ID and kind. Exception details and turn content are not logged.

A graceful worker cancellation returns its currently claimed job to the queue and reverses the
claim's attempt increment. On startup, the worker also requeues any rows left `running` by an
unclean prior process exit. This prevents durable enrichment jobs from becoming permanently stuck.

## Idle-Gated Worker

The new `harness/jobs/worker.py` module provides `ActivityTracker` and `Worker`.

### Activity tracking

`ActivityTracker` keeps:

- the number of active chat requests; and
- the monotonic time at which interactive activity most recently finished.

P2 work may start only when there are no active chats and the configured idle interval has elapsed.
The monotonic clock avoids wall-clock changes affecting scheduler behavior. Scheduler timing is
process-local and intentionally resets after a restart.

### Extract-only execution

`Worker.run_once()` claims only jobs with `kind="extract"`. It validates the payload, invokes the
schema-constrained extraction function, and marks the job done or failed. It returns whether it
claimed work, which makes idle and retry behavior deterministic in offline tests.

`Worker.run()` is the continuous in-process polling loop. After a handled job it yields to the event
loop before considering another P2 item. That yield gives a newly queued interactive request the
opportunity to mark the activity gate before a second background job begins.

A P2 extraction already in progress is not cancelled when chat arrives, matching the specification.
The gate simply prevents the next P2 job from starting.

## FastAPI Integration

`harness/api/app.py` now owns the worker lifecycle through FastAPI's lifespan context:

1. Create one shared `ActivityTracker` and extract worker for the application.
2. Start the worker task when the application starts.
3. Track every `/chat` request from middleware entry through response completion.
4. Cancel and await the worker cleanly during application shutdown.

The tracker and worker are exposed through `app.state` for controlled inspection and testing.
Non-chat routes do not delay P2 work.

The synchronous chat contract remains unchanged. The visible turn is committed before extraction;
background failure can lose or delay enrichment but cannot roll back or partially commit the
conversation.

## Failure and Security Properties

The M4 boundaries ensure:

- structured output is grammar-constrained;
- only a user-turn substring can serve as user provenance;
- secret matches never reach memory or event payloads;
- tombstones cannot race memory insertion;
- pinned and higher-trust memories remain current;
- supersession, index changes, audit events, and embedding enqueueing are atomic;
- duplicate retry output is idempotent;
- extraction failure never affects the committed conversation;
- retries are bounded; and
- interrupted durable jobs are recoverable.

Raw conversational turns remain the authoritative synchronous record established by M1. M4's
secret rejection contract applies to the derived memory and event sinks; it does not rewrite or
delete the already committed user turn.

## Acceptance Tests

`tests/m4/test_memory_extraction.py` contains 14 offline acceptance cases covering:

- atomic supersession rollback;
- successful temporal supersession;
- FTS visibility of the current row;
- vector-row rollback and deletion;
- rejection of non-verbatim source spans;
- rejection of AWS, private-key, bearer, JWT, password, and high-entropy fixtures;
- pattern-only secret events with no leaked value;
- pinned-memory conflict behavior;
- higher-trust conflict behavior;
- inferred candidates losing to explicit user facts;
- tombstone non-resurrection for an identical old span;
- worker idle gating;
- successful extraction and embedding enqueueing; and
- one retry followed by dead-job state and event emission.

At milestone completion, repository verification reported:

```text
pytest -q: 46 passed
ruff check .: all checks passed
ruff format --check .: all files formatted
```

The sole warning comes from Starlette's `TestClient` compatibility layer and the installed `httpx`
version. It does not affect M4 behavior, and no dependency was changed to suppress it.

## Repository Records and Deferred Scope

`PROGRESS.md` records the completed milestone. `DECISIONS.md` documents:

- inferred candidates using `system_inference` provenance;
- user-turn-only source-span authority;
- metadata secret scanning;
- duplicate idempotency;
- transactional tombstone rechecking;
- conditional vector deletion before M5 creates the table;
- extract-only worker scope; and
- interruption and restart recovery behavior.

M4 added no dependency outside the allowlist. It did not implement vector creation or retrieval,
embedding execution, memory APIs or CLI commands, complete deletion propagation, summaries, core
memory consolidation, or any agent-loop capability. Those remain assigned to M5 and M6.
