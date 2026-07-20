# Google Calendar MCP Bridge Implementation

Date: 2026-07-19

## Scope

Implemented the operator-ratified offline portion of `DESIGN_GCAL_MCP.md`:

- `servers/gcal_bridge.py` is a standalone stdlib-only newline JSON-RPC stdio
  server, included by the image's existing `COPY servers ./servers` step.
- Its catalog is exactly `list_events`, `get_event`, `create_event`, and
  `update_event`. The two reads advertise `readOnlyHint`; annotations do not
  alter Nous policy.
- `--api-base`, `--token-base`, and the literal `--calendar primary` are
  argv-pinned. No tool argument can choose an origin or calendar.
- Schemas and runtime validation omit attendees, conferencing, visibility,
  deletion, and arbitrary extension fields. Both writes force
  `sendUpdates=none`.

No production credential, MCP row, policy, server session, or memory source was
created. Live attachment remains separately gated.

## OAuth and network boundary

`MCP_CREDENTIAL` must be exact JSON with `client_id`, `client_secret`, and
`refresh_token`. The bridge exchanges it at the fixed `/token` endpoint, caches
the returned access token in memory only, refreshes before expiry, and performs
one forced refresh/retry after an API 401. All HTTP dispatch installs a
no-redirect handler, caps upstream reads, and maps bodies to opaque stable
errors.

The API surface calls only fixed Calendar v3 paths under the argv origin.
`list_events` caps windows at 62 days and results at 25. `create_event` requires
a lowercase base32hex caller ID so duplicate insert maps to `already_exists`
and the attach ceremony can make it verifiable with `get_event`. Update uses
PATCH semantics but remains transactional by policy.

## Observation boundary

Only seven projected fields can leave an event response: event ID, summary,
start, end, description, location, and status. List results also ship as
`structuredContent.results[]` for the gateway's per-item filtering. Output is
capped at 200,000 UTF-8 bytes; an oversized list drops whole trailing events
and marks `truncated`. Every credential component and the current derived
access token are replaced with `[REDACTED]` recursively before output. Upstream
response bodies and exception text never escape.

## Governance

`DECISIONS.md` records reads+writes, no delete, primary-only, and no
confirmation relaxation. The change introduces zero spec or stop-line
amendments and no dependency. `RISKS.md` records OAuth Testing expiry,
invited-event injection, and write-grant theft for review before live attach.
