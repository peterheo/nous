# CLAUDE.md — `tests/observability/`

Telemetry is part of correctness, not decoration. The events table is the
durable audit record; if an event is missing, the system cannot answer what
it did, and a system that cannot answer that is not auditable.

**This directory owns completeness, not duplication.** An assertion that a
denial produces `action_denied` belongs in the test that causes the denial.
What lives here is the question no individual test can answer: *is every
required event type produced somewhere, and does anything forbidden ever
reach a log?*

## Invariants

1. **Every required event type is produced by some real path.** Denied tool
   call → audit event. Confirmation → audit event. External send →
   disclosure + call + receipt. MCP drift → drift event. Memory delete →
   delete event.
2. **An audit event commits with the mutation it describes**, never
   separately. (Proven per contract in `store/`; asserted here as a
   property of the event set.)
3. **Credential values never enter a log, an event payload, or an error
   message.** Events record the pattern name only.
4. **Raw authorization headers never appear anywhere durable.**
5. **Sensitive tool parameters are redacted before an observation is
   stored**, with the re-scan backstop applied.
6. **An event payload is bounded.** A large tool output does not become a
   large event row.

## What to test

A **completeness sweep**: drive each of the five required paths against a
real database, then assert the event set contains each required type with
its identifying fields. One test, table-driven over the paths, is the right
shape — it fails loudly when a new path forgets its event.

A **leak sweep**: seed a credential into every input that reaches a durable
surface — a user message, a tool argument, a tool observation, an error
message, a provider response, a stderr line from an MCP server — then scan
every text column in the database plus captured log output. Reuse
`harness/store/audit.text_values` rather than writing a new walker.

Payload bounds: a large observation produces a bounded event row.

Log level and destination: stderr only, level from `NOUS_LOG_LEVEL`.

## What not to test

- Each event's payload schema field by field. That is the causing test's job.
- Event ordering beyond what a contract states.
- Log formatting or message wording.
- That the logging library works.
- A mirror of every assertion already made where the event is caused. If
  this directory grows a copy of `store/`, it has failed.

## Budget

**~12 test functions.** Roughly: completeness sweep 4 (parametrized over the
required paths), leak sweep 5 (parametrized over input surfaces), payload
bounds 2, logging configuration 1.

Real: the store, the gateway, the ingestion path, and the event log. Faked:
the model, providers, and the network.
