# M44 — Composition and delivery (2026-08-06)

Composition reads the exact scheduled task/action and its operator-ratified
template class from durable state. Infrastructure renders a fixed class
skeleton and persists the task/action IDs as validated `source_refs`.
External-tool provenance is visibly marked. The complete payload passes the
existing observation-grade redaction, density, and residue policy before it
can enter the durable inbox.

`schedule_digest` and `goal_report` make one schema-constrained call for a
single summary field capped at 600 characters and 180 output tokens. A call
failure, malformed response, or overlong field delivers the deterministic
skeleton alone. The other three candidates make no model call. Class,
priority, quiet-hours behavior, budgets, timing, and recipient are never model
fields.

The worker composes only after a scheduled task surfaces and reserves delivery
before provider I/O. The existing reminder adapter consumes the committed
`message_delivered` event, reads the already-scanned inbox copy, and reuses its
durable push ledger and retry path. Legacy `scheduled_task_notice` handling is
unchanged alongside it.

The API/CLI inbox mirrors composed and held messages and records read state.
No class was ratified and no live content was delivered.
