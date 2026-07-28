# CLAUDE.md — `tests/contract/`

The boundary between this system and each external provider, tested against a
**fake provider**. Two directions, and both matter:

```text
internal request  → the exact provider request we expect to send
provider response → the exact normalized observation we expect to store
```

Covers the bridges under `servers/` — Firecrawl, Exa, Google Calendar, and
`nous_status`.

## Invariants

1. **A normalized observation has the same shape whatever the provider
   returned.** Downstream code reads one envelope, never a provider-specific
   one.
2. **A provider error is a recorded failure, not an exception escaping the
   bridge.** Timeout, 4xx, 5xx, malformed body, empty body — each becomes a
   receipt.
3. **Credentials are attached at the boundary and never appear in a request
   log, a receipt, or an error message.**
4. **A provider schema change is detected, not absorbed.** An unexpected
   field shape fails cleanly rather than producing a half-populated
   observation.
5. **Provider-generated identifiers are carried through verbatim**, never
   reconstructed locally.

## What to test

Per provider, one happy path in each direction, then the failure classes:
timeout, HTTP error, malformed body, empty result set, oversized response,
and a schema drift.

Assert the *request* the bridge builds — path, method, headers minus the
credential value, and body — because that is the half a live test cannot
check cheaply and the half that silently breaks on a provider change.

Normalization: a provider's field naming, pagination shape, and timestamp
format all collapse into the harness's observation envelope.

## What not to test

- The provider's own behavior. It is not ours; that is what `live/` is for.
- HTTP mechanics. `httpx` works.
- Retry and budget policy. Those are gateway concerns, proven in `unit/` and
  `integration/`.
- Every field of a large provider payload. Assert the fields normalization
  reads, plus that unknown fields are ignored rather than fatal.
- A separate case per HTTP status when one class — 4xx, 5xx — behaves
  identically.

## Budget

**~15 test functions**, roughly 4 per provider bridge plus shared
normalization. Note the historical cost: the old bridge tests spent 10.7 s of
a 28 s suite in `ThreadingHTTPServer.shutdown()` polling. If a socket server
is used, set `poll_interval=0.01`.

Fake the provider and the network. The bridge, the normalization, and the
credential-attachment path all run for real.
