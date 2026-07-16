# Phase 4 Vikunja Reminder Adapter Implementation

## Purpose

Provide the concrete service behind Phase 4's already-ratified `create_reminder` provider contract.
This is post-M16 provider infrastructure, not M17 and not a Phase 4 Part II activation.

## Implementation

- The independent `peterheo/nous-reminders` repository now contains a Python 3.12 standard-library
  HTTP adapter with no third-party runtime packages.
- The public contract is `POST /reminders` plus
  `GET /reminders/by-idempotency/<key>`. Prefix-stripped aliases support a Tailscale Serve
  `/reminders` mount without changing the external Nous contract.
- Every reminder endpoint requires a constant-time-checked bearer token. POST additionally requires
  matching `Idempotency-Key` header and JSON body values, rejects unknown fields, caps the body,
  validates title and notes limits, and normalizes timezone-aware RFC3339 timestamps to UTC.
- A SQLite ledger commits the idempotency key, normalized intent hash, and deterministic marker
  before any Vikunja mutation. Same-key/same-intent calls replay the saved receipt; a changed intent
  returns conflict.
- Before every create, the adapter scans the configured Vikunja project's tasks for a SHA-256-derived
  marker embedded in the description. If Vikunja accepted a task but the response or ledger commit
  was lost, the next request reconstructs the receipt instead of creating a duplicate. Lookup can
  also recover a completed receipt when the adapter ledger itself is missing.
- The Vikunja translation uses its project task creation route, preserves notes plus the marker,
  and sets the absolute reminder and due date to the normalized requested time.
- Docker Compose adds a non-root adapter on loopback port 3457 with a read-only filesystem, limited
  tmpfs, `no-new-privileges`, persistent ignored ledger storage, and a local health check. A
  `.dockerignore` excludes credentials, runtime databases, backups, and Git metadata from builds.
- Operations now back up the adapter database through SQLite's online backup API and check both
  adapter health and ledger integrity. The runbook documents the existing-host upgrade, distinct
  hop secrets, Tailscale path routing, macOS Keychain, and exact Nous egress configuration.

## Reliability Boundary

The adapter makes provider-task creation idempotent and crash-reconcilable. It does not prove that
Vikunja delivered a notification or compensate for a reminder that becomes due while Vikunja is
offline. Missed-delivery auditing and a push relay remain separate later reliability work.
