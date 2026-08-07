# M43 — Classes, store, and budgets (2026-08-06)

Phase 11 landed dormant under the recorded §0 waiver:
`[initiative].enabled = false` and migration 0018 creates no message-class
rows.

Implemented:

- a closed registry containing the five candidate class contracts;
- operator-only class ratify, mute, unmute, retire, global mute, and status
  surfaces, with matching CLI operations;
- `message_classes`, singleton initiative state, the durable inbox, scheduled
  template class binding, and action-to-message linkage;
- composition refusal while disabled, for ordinary tasks, for class/template
  mismatch, for retired classes, and for empty, dangling, grant, or correction
  source references;
- counted class/global daily budgets, inviolable local quiet hours, digest
  holds, mute holds, and inbox retention of every held message;
- transaction-scoped audit events and crash hooks for class ratification,
  composition/action linking, and delivery reservation.

Delivery use is counted from committed `originated_messages` rows, never from a
mutable decrement. A rollback therefore consumes no budget, and replay of a
reserved delivery returns the original row without a second event.

No dependency, provider, recipient, egress host, emergency class, or
quiet-hours override was added.
