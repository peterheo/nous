# Google Calendar Deterministic Create IDs

## Problem

A confirmed live create reused a patterned `event_id` that had already been
used by an earlier Calendar test. Google returned HTTP 409, which the bridge
reported as `already_exists`; the agent surfaced only `mcp_tool_error`. Asking
the model to invent a random provider ID made correctness depend on model
sampling and allowed unrelated events to collide.

## Implementation

- The Calendar create schema marks `event_id` with the narrowly allowlisted
  `x-nous-generated: idempotency-sha256-hex-32` extension and the existing
  locally implemented `base32hex_id` format.
- MCP discovery preserves only that exact extension/format pair. The registry
  validates the declaration, removes generated fields from the model-facing
  schema, and rejects any model-supplied value for them.
- Immediately before durable action dispatch, the harness derives each marked
  field from SHA-256 over the tool ID, field name, and action idempotency key,
  truncated to 32 lowercase hexadecimal characters. The bound arguments are
  what persistence hashes and what the user confirms. Recovery reuses the
  stored value; a new attempt key produces a different value.
- Durable action execution explicitly revalidates infrastructure-bound fields.
  Other tools and ordinary caller-supplied base32hex fields retain their prior
  behavior.
- Repeat-action fingerprints omit infrastructure-generated fields, preserving
  loop detection over the model-requested arguments even though each new
  attempt receives a different provider ID.
- On a Calendar create 409, the bridge performs `get_event(event_id)`. It
  reports an idempotent success only when the existing ID, summary, optional
  description/location, and start/end values match the requested payload.
  Otherwise it fails with `event_id_collision`.

No confirmation, disclosure, credential, host, Calendar scope, or tool-catalog
authority changed. Deployment is separate because the schema snapshot change
will correctly revoke the existing relaxed receipt policy until re-acknowledged.
