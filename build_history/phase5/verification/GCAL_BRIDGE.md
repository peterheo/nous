# Google Calendar MCP Bridge Verification

Date: 2026-07-19

> **Partly superseded, 2026-07-29.** The bridge now exposes five tools, not
> four, and delete is no longer absent. See
> `GCAL_DELETE_TOOL.md` and the DECISIONS.md entry it names. Everything else
> below still holds.

## Offline acceptance coverage

`tests/servers/test_gcal_bridge.py` uses a local fake token/Calendar API and
real bridge subprocesses to prove:

- exact four-tool discovery through raw JSON-RPC and Nous's production
  `MCPClient`/official SDK path;
- primary-calendar-only argv validation, additional-properties rejection, and
  attendee/delete/calendar-input absence;
- refusal without the exact three-field credential JSON;
- OAuth refresh request shape, in-memory caching, and exactly one 401 refresh
  retry;
- RFC 3339 list bounds, the 62-day window, 25-result cap, and deterministic
  all-day/timed event mapping with no timezone guessing;
- fixed Calendar v3 paths, attendee-free JSON bodies, PATCH semantics, and
  `sendUpdates=none` on both writes;
- duplicate insert mapping to stable `already_exists`;
- recursive redaction of client ID, client secret, refresh token, and derived
  access token from successful observations and errors;
- `structuredContent.results[]`, the 200,000-byte cap, redirect refusal, no
  filesystem writes, no subprocess surface, stdlib-only imports, and no Google
  dependency.

The fixture makes loopback connections only; the default suite never calls a
real Google endpoint.

## Results

- Targeted bridge suite: 11 passed.
- Full Python 3.12 offline suite: 427 passed, 2 live tests deselected. The
  execution wrapper's bounded command window required five exhaustive test-path
  groups plus the three remaining top-level modules; their counts sum to the
  427 tests collected by the complete run.
- `ruff check .` and `ruff format --check .`: all checks passed.

## Deliberately pending live evidence

No claim is made for OAuth consent/publishing status, root-only credential
placement, live Google behavior, MCP registry state, a containment scan, or a
confirmed task call. Those checks belong in
`build_history/phase5/verification/LIVE_GCAL_ATTACH.md` only after a separate
operator direction to attach the server.
