# Google Calendar Effect Observation Repair

## Problem

Google Calendar writes surfaced three defects behind the same `effect_not_observed` symptom:

1. The verifiable MCP adapter populated the configured lookup parameter with the action's internal
   idempotency key instead of an explicit confirmation-bound provider ID.
2. A successful MCP lookup represented as text content was classified as missing unless it also
   carried an HTTP status or structured `status` field.
3. Failed writes were reconciled anyway, replacing the actionable original error. Live receipts
   showed GCal had rejected three model-generated IDs containing underscores or hyphens as
   `invalid_argument:event_id`; none of those writes reached Google.

## Implementation

- When a verifiable MCP policy's `verify_key_param` names a field in the confirmed action arguments,
  the lookup tool now receives that exact durable value.
- When no matching action argument exists, reconciliation retains the established internal
  idempotency-key behavior.
- A successful MCP lookup counts as completed whether its content is structured or text-only. An
  explicit structured status can still report `pending` or `missing`, and MCP `isError` still fails.
- Reconciliation runs only after the write itself succeeds. A rejected create now preserves its
  original `mcp_tool_error` observation so the agent can correct its arguments.
- The GCal create-tool description explicitly requires a random, separator-free 32-character
  lowercase hexadecimal `event_id`, within Google's base32hex alphabet.
- GCal declares the locally allowlisted `base32hex_id` format. MCP schema reduction preserves only
  that known constant-time format (never the server's arbitrary regex), and the registry rejects
  malformed IDs before dispatch or confirmation.
- No retry, confirmation, disclosure, credential, host, or server-policy behavior changed.

For the `gcal` policy (`verify_tool=get_event`, `verify_key_param=event_id`), both creation and
verification now address the same event.
