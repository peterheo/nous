# M6 Implementation: Summaries, Core Memory, and Memory Management

## Purpose

Milestone M6 completes the Phase 2 memory lifecycle around the M4 write path and M5 retrieval path.
It adds rolling session summaries, a versioned core digest with review gates, complete atomic memory
deletion, background maintenance scheduling, memory/core HTTP management, and a matching CLI.

The implementation preserves raw conversation turns as authoritative records and keeps derived
summaries, embeddings, and core digests rebuildable.

## Session Summaries

### Overflow selection

`harness/store/summaries.py` owns all summary SQL. `overflow_span()` starts after the most recently
covered sequence and totals unsummarized turn estimates. When that total exceeds the configured
recent-turn budget, it selects the oldest complete user/assistant pairs until the remaining raw
window fits.

Pair-level selection avoids summaries ending between the user request and its assistant response.
The selected turns are read only; no turn row is deleted or rewritten.

### Cumulative summary content

`harness/memory/summarize.py` gives the model both the prior cumulative summary and the next raw
overflow span. The plain-text prompt asks for durable topics, decisions, outcomes, open questions,
and commitments.

The result is deterministically capped at 1,200 characters, which cannot exceed 300 tokens under
`len(text) // 4`. The new summary row records only its newly covered raw sequence range, while its
content incorporates the prior summary. Chat can therefore serve the latest row as one coherent
session-summary block. Generated summary text passes through the secret detector before storage;
a match writes only a pattern-name event and sends the job through bounded retry.

Summary insertion, session `summary_version` increment, and `summary_written` event are one
transaction.

## Versioned Core Memory

`harness/store/core.py` implements the durable core-digest review workflow:

- `served()` returns the newest non-pending version.
- `pending()` returns the newest held review candidate.
- `write()` creates the next integer version with its diff and provenance.
- `user_edit()` creates an immediately active `created_by="user"` version.
- `approve()` activates the newest pending candidate and updates session core versions.

Every write and approval appends an audit event in the same transaction as its state change.

### Consolidation

`harness/memory/consolidate.py` loads only currently valid, non-tombstoned memories and asks the
model for a concise plain-text digest. User-pinned memory values are supplied in a separate
`PINNED VERBATIM` section.

The deterministic post-processor splits pinned values into lines, places each unique pinned line
verbatim at the start, and admits generated lines whole until the configured core-memory budget.
If pinned content alone exceeds the budget, the job fails and follows bounded worker retry instead
of damaging a user pin.

The final generated digest is also secret-scanned before version creation, preventing a local model
from copying credential-shaped raw text into the always-injected core block.

### Diff and review threshold

Core changes use a line-level unified diff. Changed fraction is derived from unmatched lines in a
`SequenceMatcher`, divided by the larger old/new line count.

- The first digest auto-applies because there is no old version to serve.
- A later fraction at or below the configured threshold auto-applies.
- A later fraction above the threshold is written with `pending_review=1`.

Pending candidates are durable and inspectable, but `served()` and chat continue using the prior
active version until explicit approval.

## Atomic Memory Deletion

`harness/store/memories.py::delete()` implements the complete deletion transaction:

1. Load the original subject, source span, and FTS row ID.
2. Blank `value` and set `source_span=NULL`.
3. Set `tombstoned=1`.
4. Insert or refresh `(subject_key, sha256(source_span))` in `tombstones`.
5. Remove the blank FTS replacement row created by the update trigger.
6. Delete the sqlite-vec row.
7. Append `memory_deleted` without deleted content.
8. Enqueue a core consolidation unless one is already active.

All operations use one SQLite transaction. An injected exception after record erasure restores the
original value/span, FTS hit, vector row, tombstone state, event state, and job state.

The durable tombstone prevents extraction of the identical old source span from authoritative raw
turns. Subsequent consolidation reads `list_current()`, so deleted values do not enter the rebuilt
core prompt.

## Maintenance Scheduling and Worker

`harness/store/jobs.py::schedule_maintenance()` discovers work while the P2 gate is open:

- A summarize job is queued when a session's unsummarized token total exceeds the recent budget.
- A consolidate job is queued after the configured number of new sessions since the latest
  consolidation-job snapshot.
- Existing queued/running jobs prevent duplicates.
- A pending core review prevents another automatic consolidation candidate.

The existing in-process worker now claims `summarize` and `consolidate` alongside `extract` and
`embed`. All four kinds retain priority ordering, `run_after`, idle gating, retries, dead-job events,
graceful cancellation, and restart recovery.

Deletion-triggered consolidation is enqueued inside the deletion transaction, ensuring the core
rebuild marker cannot commit without the deletion itself.

## Chat Context Integration

Before context assembly, `/chat` loads:

- the newest actively served core-memory version; and
- the latest cumulative summary for the current session.

They enter the existing exact block layout through typed `ContextItem` envelopes with stable source
IDs (`core_<version>` and `sum_<id>`). Existing context budgets and preservation priorities remain
authoritative.

A large pending digest is never injected. After approval it becomes the newest served version and
is used on subsequent turns.

## Memory HTTP API

M6 adds the specified management operations:

- `GET /memory?q=` lists current memories with optional literal subject/value filtering.
- `POST /memory` creates an explicit user-statement semantic memory.
- `PATCH /memory/{id}` edits a value and/or pin state.
- `DELETE /memory/{id}` executes the atomic deletion contract.
- `GET /core-memory` returns the actively served digest.
- `PUT /core-memory` creates a direct user version.
- `POST /core-memory/approve` approves the newest pending candidate.

`GET /core-memory/pending` is added for review of the held content and unified diff while keeping
the specified active endpoint's serving semantics unchanged.

User edits supersede the targeted current memory, delete its old vector atomically, carry the
requested pin state, and enqueue a new embedding. A direct user edit may intentionally replace a
pinned row; automatic extraction still may not.

User memory/core values pass through the M4 secret detector. Rejections append only the pattern
name and never store the rejected content in memory/events. Direct core edits are also checked
against the configured token cap.

## Memory CLI

`python -m harness.cli.memory` wraps the HTTP API and supports:

- `list` and `search`;
- `create`;
- `edit`;
- `pin` and unpin;
- `delete`;
- `core` and `core-pending` review;
- `core-edit`; and
- `core-approve`.

It loads the same TOML configuration as the server, attaches the bearer token when configured, and
prints stable formatted JSON responses.

## Verification

`tests/m6/test_summaries_core_memory.py` verifies:

- oldest-window summarization and raw-turn retention;
- small-diff auto-application;
- large-diff pending review while the old digest remains served;
- approval behavior;
- verbatim pinned-memory carry-forward;
- direct user core versions;
- atomic deletion rollback;
- successful record/FTS/vector/tombstone/event propagation;
- deletion persistence through consolidation;
- memory and core HTTP management; and
- idle-worker scheduling of due summary and consolidation work.

At M6 completion, the full offline suite passes along with Ruff lint and format checks. No dependency
outside the allowlist was added.

## Deferred Scope

M6 does not add the M7 scenario/golden harness, an agent loop, side-effecting tools, network tools,
rerankers, a knowledge graph, exact tokenization, a web UI, or external telemetry. Those remain
outside this milestone or behind explicit stop lines.
