# M15 Implementation: Fire-and-Forget Ambiguity Safety

## Purpose

M15 implements the stable fire-and-forget receipt contract without adding a production sender.

## Implementation

- Registration requires `confirmation_policy="always"` and structurally forces `max_retries=0`.
- `record_send_attempt` commits a single event for the durable action before gateway network I/O.
- A second execution attempt for the same action is refused before the transport, and the agent loop
  refuses a repeated fire-and-forget action fingerprint.
- Startup recovery leaves the action pending, writes a user-wait checkpoint, emits
  `external_ambiguity_routed`, and never creates or dispatches a retry.
- The confirmation renderer obtains provider, exact host, and data categories from the durable
  external-call row. It does not display recipient, body, or model-supplied disclosure text.

## Production Boundary

The only sender is a test-owned `MockTransport` fixture. It is absent from `build_registry`, the
capability catalog, application startup, configuration, and Keychain services.
