# Agent Memory Retrieval Repair

## Purpose

Repair the observed failure where agent tasks did not use a retrievable personal fact unless the
user explicitly requested memory lookup. This is corrective work after M16, not M17 or Phase 4
Part II.

## Implementation

- Fixed sentence classification so a provenance span containing its own period is not treated as a
  question merely because a later sentence contains a question mark.
- Added one deterministic subject-key expansion for location-intent goals, allowing phrases such as
  “my area” to retrieve `profile.home_city` without requiring the user to mention memory.
- Added a `memory_retrieval_completed` event containing the exact candidate, admitted, and rejected
  memory IDs. Task detail and the interactive shell expose the latest completion or degradation.
- Added `POST /task-session`; the shell lazily creates one session and reuses it across tasks.
- Added bounded same-session continuity: at most three prior terminal tasks in context and two prior
  goals as retrieval queries. Goal and result text are capped before context budgeting.
- Replayed the original Falls Church statement through the corrected extractor, retaining its source
  span and source event, then completed its embedding job.
- Normalized Worker result URLs by allowing only HTTP(S) and stripping query strings and fragments.
  Queryless public URLs no longer trigger the structural high-entropy heuristic, while explicit
  credential patterns remain unchanged.
- Changed redacted tool output into a failed `secret_detected` receipt, preventing it from satisfying
  observational criteria or supporting an evidence-free completion.

## Boundaries

No plan-template memory, procedural memory, cross-session learning, new reranker, or semantic
reviewer was added. Retrieval remains bounded by the existing Phase 2 pipeline and agent deadlines.
The location expansion is a fixed query keyed to user intent, and prior task context is shell-session
state rather than durable learned behavior.
