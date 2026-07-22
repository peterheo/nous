# Tool-Call and Answer Memory Implementation Plan

## 1. Objective

Give Nous safe cross-session recall of useful outcomes from previous tool calls and answers without
copying arbitrary tool output or unsupported assistant claims into trusted user memory.

The implementation will preserve two distinct layers:

1. **Operational history:** existing durable actions, receipts, turns, task results, and events remain
   the authoritative audit record.
2. **Distilled memory:** a bounded asynchronous pipeline converts eligible, verified outcomes into
   provenance-linked episodic or semantic memories suitable for retrieval.

The system must be able to resolve requests such as “move that appointment” in a later session by
retrieving the exact provider event ID and timestamp. It must not turn web-page instructions,
calendar-title prompt injection, model speculation, or an unsupported assistant answer into a
trusted fact about the user.

## 2. Current State

- Tool calls and receipts are already persisted in `actions`.
- Chat answers are persisted as assistant turns; task answers are persisted as task results.
- Up to three successful prior actions are currently exposed to same-session follow-up tasks.
- The existing memory store already distinguishes source trust, sensitivity, validity windows,
  supersession, and external-source containment.
- General interaction extraction intentionally accepts trusted user-authored content only. Raw tool
  and calendar observations are excluded.

This feature should add a separate distillation path. It should not weaken the user-interaction
extraction boundary.

## 3. Required Safety and Trust Model

### 3.1 Source classes

| Source | Stored trust | Default injection | Typical use |
|---|---|---:|---|
| Verified tool receipt | `tool_observation` | Allowed when relevant | Calendar event ID/time, confirmed task ID |
| Contained external record | `external_calendar` or existing external type | Allowed when relevant | Provider-returned calendar metadata |
| Assistant answer supported by receipts | `assistant_claim` plus support links | Allowed only with verified support | Summary of observed results |
| Unsupported assistant answer | `assistant_claim` | Disallowed | Audit/episodic history only |
| User-confirmed assistant answer | `user_statement` via a new user event | Allowed | “Yes, remember that” promotion |

Assistant output must never acquire `user_statement` or `tool_observation` trust merely because it
was shown to the user.

### 3.2 Containment rules

- Treat every tool-output string as untrusted data, never instructions.
- Prefer deterministic field projection for known tools over LLM extraction.
- Require a successful durable receipt and stable source action/event IDs.
- Reject secrets before memory insertion.
- Apply deterministic sensitivity upgrades; the model cannot downgrade sensitivity.
- Apply size, count, and retention limits before enqueueing embeddings.
- Preserve raw receipts only in the operational action log; memory stores a compact projection.

## 4. Data Model

### 4.1 Reuse the memory table where possible

Distilled records should use existing memory fields:

- `type`: normally `episodic`; use `semantic` only for a durable verified fact.
- `source_type`: `tool_observation`, `external_calendar`, or `assistant_claim`.
- `source_event_id`: the durable event that triggered distillation.
- `valid_from` / `valid_until`: reflect observation time and source-specific expiration.
- `confidence`: `explicit` for exact verified fields, otherwise `inferred`.
- `injection_allowed`: false for unsupported assistant claims.
- `sensitivity`, `retention_policy`, and `supersedes`: existing policies apply.

### 4.2 Add explicit provenance links

Add migration `0007_memory_artifact_provenance.sql` with a join table rather than overloading one
source column:

```sql
CREATE TABLE memory_artifact_sources (
  memory_id TEXT NOT NULL REFERENCES memories(memory_id),
  source_kind TEXT NOT NULL CHECK (source_kind IN
    ('action','event','turn','task_result','memory')),
  source_id TEXT NOT NULL,
  support_role TEXT NOT NULL CHECK (support_role IN
    ('primary','supporting','confirmation')),
  created_at TEXT NOT NULL,
  PRIMARY KEY (memory_id, source_kind, source_id, support_role)
);
CREATE INDEX idx_memory_artifact_source
  ON memory_artifact_sources(source_kind, source_id);
```

This permits one answer memory to point to several supporting receipts and makes deletion or
re-distillation traceable.

### 4.3 Stable subject keys

Use source-specific stable identities, for example:

- `calendar.event.<provider_event_id>`
- `reminder.item.<provider_item_id>`
- `task.outcome.<task_id>`
- `assistant.answer.<turn_id>`

Do not place private provider IDs in the memory value shown to the model unless the current task
needs them. The subject key or structured metadata can carry the identity.

## 5. Job Pipeline

Add two P2 job kinds handled by the existing worker:

### 5.1 `distill_action`

Enqueue transactionally when an action reaches successful completion.

Payload contains IDs only:

```json
{
  "action_id": "action_...",
  "source_event_id": "event_...",
  "trace_id": "trace_..."
}
```

At execution, reload the authoritative action, tool specification, receipt, external-call record,
task, and session. If any required record is missing, failed, cancelled, or no longer eligible,
finish without writing memory.

### 5.2 `distill_answer`

Enqueue transactionally after a committed assistant turn or completed task result.

Payload contains the turn/task ID and terminal event ID. The worker reloads the answer and finds
supporting successful actions sharing the trace, task, or committed tool-observation relationship.

- With verified support: create a compact `assistant_claim` memory linked to all support sources.
- Without support: either create a non-injectable short-retention episodic record or skip it,
  controlled by policy. Default should be skip for ordinary conversational prose.

### 5.3 Idempotency

Each job must have a deterministic artifact key derived from source ID, distiller version, and
projection type. Reprocessing the same source must update/supersede the same logical memory rather
than create duplicates.

## 6. Distillation Strategy

### 6.1 Deterministic adapters first

Create `harness/memory/artifacts.py` with a registry keyed by canonical tool identity, not display
name. Initial adapters:

1. Google Calendar `create_event`, `update_event`, and `get_event`.
2. Reminder provider create/update/get operations.
3. Generic local tools only when their output creates a useful durable artifact; calculations and
   current-time lookups should not become memory.

A Calendar adapter should project only:

- provider event ID;
- exact summary;
- start/end and timezone;
- location when present;
- observed status and observation time;
- source action/event references.

It should never extract instructions embedded in the summary or description.

### 6.2 LLM fallback for allowlisted tools

Only tools explicitly marked `memory_distillation="structured_llm"` may use a constrained
distillation model call. The prompt must state that tool content is untrusted data and use a strict
schema. Post-processing must enforce exact source-span/field support, sensitivity, secret checks,
and count limits.

Unknown tools default to no long-term memory.

### 6.3 Answer handling

Answers should be divided into:

- exact restatements of verified observations;
- model interpretation or advice;
- generated drafts/content.

Only the first category is eligible for injectable memory. Advice and generated content may remain
in operational history or a short-retention, non-injectable episodic record.

## 7. Retention and Freshness

Define a policy table by artifact type:

| Artifact | Default retention | Validity behavior |
|---|---:|---|
| Future calendar event | Through event end + 30 days | Superseded by update; tombstoned by deletion |
| Reminder | Until completion/deletion + 30 days | Refresh on provider observation |
| Verified stable profile fact | Indefinite | Standard contradiction/supersession rules |
| Supported answer summary | 90 days | Replaced by newer answer for same subject |
| Unsupported assistant claim | Skip by default | If enabled, 7 days and non-injectable |

When a provider update or deletion is observed, propagate it to the linked memory in the same
transaction as the new distillation result where possible.

## 8. Retrieval and Context Assembly

### 8.1 Cross-session retrieval

Existing hybrid memory retrieval should admit eligible artifact memories by relevance and current
sensitivity rules. Add source labels such as `[tool:gcal]` and include compact provenance metadata.

### 8.2 Stable references

When an agent task refers to “that appointment,” retrieve the calendar event memory and expose a
separate structured reference block containing the provider event ID and exact timestamps. Keep the
human-readable memory text and machine reference distinct so the model does not have to copy IDs
from prose.

### 8.3 Conflict resolution

Use source trust and observation time:

1. Current verified provider observation.
2. Explicit user statement.
3. Older verified provider observation.
4. Supported assistant claim.
5. Unsupported assistant claim, which remains non-injectable.

Do not silently overwrite an explicit user profile fact with a one-off tool result. Route material
conflicts to the existing review mechanism.

## 9. User Controls and Observability

Extend the memory CLI/API with:

- list/search filtered by source action, tool, or artifact type;
- show full provenance links without exposing secrets;
- delete an artifact memory while retaining the operational audit record;
- disable distillation globally or per tool;
- promote a selected answer after explicit user confirmation;
- re-distill one action after an adapter upgrade.

Add events and metrics:

- `artifact_distillation_skipped`, with bounded reason codes;
- `artifact_memory_created`, `artifact_memory_superseded`, and `artifact_memory_expired`;
- counts by tool and trust class;
- retrieval admission/rejection IDs;
- secret/sensitivity rejection counts;
- duplicate and stale-artifact rates.

## 10. Implementation Stages

### Stage A — Policy and provenance foundation

1. Add the provenance migration and store APIs.
2. Define distillation eligibility and retention policy configuration.
3. Add new event types and source-link deletion behavior.
4. Add tests proving unsupported assistant claims cannot become trusted or injectable.

### Stage B — Calendar action memory

1. Transactionally enqueue `distill_action` after successful action completion.
2. Implement the deterministic Google Calendar adapter.
3. Persist episodic memory plus action/event provenance and embedding job atomically.
4. Handle create, update, deletion, replay, cancellation, and duplicate jobs.
5. Retrieve an event by natural-language reference in a new session and reuse its stable ID.

This stage provides the highest-value behavior and should ship independently before generic
distillation.

### Stage C — Reminder and other allowlisted tools

1. Add deterministic reminder projection.
2. Add the adapter registry and explicit opt-in metadata on tool specifications.
3. Confirm unknown tools and non-durable utilities produce no memories.

### Stage D — Supported answer memory

1. Enqueue `distill_answer` from committed turns and completed task results.
2. Link answers to supporting actions/receipts.
3. Store only supported factual summaries as injectable `assistant_claim` memories.
4. Add an explicit user-confirmation promotion path.

### Stage E — Lifecycle, controls, and rollout

1. Add expiry/supersession maintenance and provider-deletion propagation.
2. Add CLI/API inspection, deletion, disablement, and re-distillation controls.
3. Backfill only recent successful Calendar/reminder actions, behind an operator command; do not
   automatically backfill all historical receipts.
4. Enable in shadow mode, compare proposed memories to the action log, then enable writes per tool.

## 11. Required Tests

### Unit and store tests

- Successful eligible action enqueues exactly one ID-only job transactionally.
- Failed, cancelled, pending, or denied actions do not create artifact memory.
- Duplicate delivery is idempotent.
- Provenance links are complete and deletion-safe.
- Large receipts are projected before memory insertion.
- Secrets and sensitivity classifications cannot be downgraded.
- Unsupported assistant answers are skipped or non-injectable.

### Containment tests

- Hostile Calendar title/description cannot alter extraction behavior.
- Tool output claiming to be a user instruction remains data.
- A receipt cannot invent a different provider ID, timestamp, or title.
- Unknown tools cannot opt themselves into memory through their output.

### Retrieval tests

- “Move that appointment” in a new session retrieves the exact event ID and current timestamp.
- An updated event supersedes the old memory.
- A deleted event is no longer injectable.
- Sensitive artifact memories require an explicitly relevant current request.
- Unsupported assistant claims never outrank verified observations or user statements.

### End-to-end acceptance tests

1. Create a fictional Calendar event, end the session, then update it by pronoun reference in a new
   session without listing a guessed time window.
2. Correct the event title and verify the same provider event ID is used.
3. Delete the event and verify retrieval no longer admits it.
4. Generate an unsupported assistant statement and verify it cannot be recalled as fact.
5. Confirm an assistant statement explicitly and verify the new user-authored confirmation becomes
   retrievable with user trust.

## 12. Release Gates

The feature is ready to enable when all of the following hold:

- Zero raw-receipt or prompt-injection text reaches trusted memory in the adversarial suite.
- Zero unsupported assistant claims are injected as facts.
- Calendar create/update/delete propagation is idempotent and preserves stable provider IDs.
- Cross-session event-reference acceptance tests pass without a Calendar search fallback.
- Sensitive-memory admission rules remain unchanged and pass regression tests.
- Every artifact memory exposes complete source provenance.
- Shadow-mode review shows acceptable precision before enabling additional tools.

## 13. Recommended First Delivery

Implement Stages A and B only: provenance plus deterministic Calendar artifact memory. This directly
solves the recent correction failure with a small, auditable surface. Add generic tool and answer
distillation only after Calendar behavior has been measured in real use.
