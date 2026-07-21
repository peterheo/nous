# Design: Google Calendar MCP Server (`gcal`)

**Status: ratified for offline implementation 2026-07-19; live attachment
directed, enabled, and read-verified 2026-07-20; write verification remains
pending explicit operator confirmation.**
The implementation direction answered §10 as proposed. The later live-fix
direction authorized deployment and registration: the production server row
and reviewed policies now exist. After two contained credential corrections,
Google accepted the exact `calendar.events` scope and a confirmed live
`list_events` task succeeded. The server is enabled; mutation verification is
still deliberately unclaimed. This design makes **zero spec amendments and
zero stop-line changes**.

## 1. Goal

Let the assistant read and write the operator's Google Calendar from
inside dispatched, confirmed task actions: agenda questions ("what's on
Friday afternoon"), scheduling ("put lunch with Dana at noon Tuesday"),
and follow-up edits. One Google account, one operator-pinned calendar.
This is the first proposed MCP attachment whose value is a *mutation*
beyond `create_reminder` — that fact drives most of this document.

## 2. Governing constraints (why no spec changes)

- Phase 5 governs the whole shape: operator-only attach, `mcp.` namespace,
  deny-biased defaults, gateway confirmation/disclosure/secrets/caps,
  calls only inside dispatched task actions. All of it applies unmodified.
- Stop-line check: calendar mutation is not payment, financial, or
  account-creation, so no §9 bullet forbids the server.
- One tension, stated once for the ratifier: `BUILD_SPEC_PHASE4.md` §6.5
  recorded, as an evidence finding, that `create_calendar_event` was not a
  production tool because no durable-history request had asked for
  calendar mutation. Phase 5 §0.2 amended that closed list up to the
  server level, so attaching `gcal` is legal — but the Phase 4 evidence
  paragraph has not been contradicted by new usage evidence either.
  Attaching writes is therefore a Phase 5-style *product-goal* authority
  decision (the §0 provenance pattern), and §10 question 1 makes it
  explicit rather than smuggling it inside "attach the server".
- Third-party side effects are excluded by construction: `send_email` is
  not ratified, and Google emails attendees when events carry them. The
  bridge therefore has **no attendees field in any schema** and pins
  `sendUpdates=none` on every write, so no ratified-tool boundary is
  crossed by the back door.
- No keep/drop trial is proposed: unlike Exa vs. `web_search`, nothing
  ratified duplicates this capability (`create_reminder` remains the sole
  path for reminders; a calendar event is not a reminder).

## 3. Proposal — narrow in-repo bridge

`servers/gcal_bridge.py`: standalone, stdlib-only stdio MCP server on the
exact `exa_bridge.py` skeleton — no new dependency, no Node runtime, no
filesystem writes, no redirects, opaque credential-free upstream errors,
200 KB pre-gateway output cap, baked into the image (deploying it is an
image rebuild per the environment notes).

Argv-recorded configuration (operator-entered at attach, immutable to the
model, per §6.4):

- `--api-base https://www.googleapis.com` — the only data origin
- `--token-base https://oauth2.googleapis.com` — the only auth origin
- `--calendar primary` — exactly one calendar id; **no tool takes a
  calendar parameter**, so model text can never name a calendar

Tools (four; every schema `additionalProperties: false`):

| Tool | Effect | Notes |
|---|---|---|
| `list_events(time_min, time_max, query?, max_results≤25)` | read | RFC 3339 bounds, window capped at 62 days; emits `structuredContent` with `results[]` so the gateway's per-item redaction applies (the Firecrawl mid-ceremony lesson) |
| `get_event(event_id)` | read | single-event observation; doubles as the verify tool |
| `create_event(summary, start, end, description?, location?)` | mutation | Nous derives a base32hex provider `event_id` from the durable action idempotency key before persistence and confirmation; the raw bridge still requires that bound field. On a duplicate id, the bridge fetches the existing event and succeeds only when its requested fields match; otherwise it returns `event_id_collision`. |
| `update_event(event_id, summary?, start?, end?, description?, location?)` | mutation | PATCH semantics; only listed fields, so attendees/visibility/conferencing are unreachable |

`start`/`end` accept either `YYYY-MM-DD` (all-day) or RFC 3339 with an
explicit UTC offset; the bridge maps to the API's `date`/`dateTime` forms
and never guesses a timezone. The ratified v1 has no delete tool.
Annotations report the two reads as `readOnlyHint: true` and are, as
always, operator display only.

## 4. Credential and OAuth plan

- One credential, `gcal-oauth`, placed via the established
  Bitwarden-to-root-only-file workflow: a JSON value
  `{client_id, client_secret, refresh_token}` from a one-time OAuth
  consent the operator performs on their own machine (loopback flow on
  their own Cloud project). The harness is never part of the consent
  flow; the management surface stores only `credential_ref: gcal-oauth`.
- Scope minimization: request exactly
  `https://www.googleapis.com/auth/calendar.events`. Never the full
  `auth/calendar` scope.
- The bridge exchanges refresh token → access token against `--token-base`
  at call time, caches the access token in process memory only, retries
  the refresh once on 401, and persists nothing.
- Redaction extends the existing `_redact` precedent to **derived**
  values: client secret, refresh token, and the current access token are
  all replaced with `[REDACTED]` in every outgoing text and error.
- Operational trap, recorded as a RISKS row: refresh tokens issued by an
  OAuth client left in "Testing" publish status expire after 7 days. The
  ceremony checklist verifies the client's publish status before attach.

## 5. Policies, receipt classes, recovery

Registration defaults stand for every tool: `side_effect = external`,
`confirmation_policy = "always"`, `receipt_class = "transactional"`,
config timeout and output cap. Proposed operator policy actions at
attach, all inside §6.5's existing non-deferred machinery:

- `create_event` → `verifiable`, `verify_tool = get_event`,
  `verify_key_param = event_id`. The provider ID is infrastructure-owned:
  it is derived deterministically from the durable action idempotency key,
  added before action persistence, and therefore covered by the same
  argument hash and confirmation as the user-visible event fields.
  `get_event` receives that exact persisted value. Replaying the same action
  reuses the same provider ID; a new attempt gets a new one.
- `update_event` stays `transactional`: `get_event` shows current state
  but cannot prove whether a particular patch applied, so an ambiguous
  in-flight failure routes to the user and never auto-retries.
- `data_categories`: reads — "query time ranges"; writes — "event title,
  times, description, location".
- No confirmation relaxation in v1, including for the reads. Consequence
  worth naming: a Phase 6 scheduled morning-agenda task cannot run while
  `list_events` requires interactive confirmation; any relaxation is a
  separate recorded operator decision backed by usage evidence.

## 6. Security analysis

- **Credential blast radius**: `calendar.events` excludes mail, drive, and
  account control, but theft can reach calendar events at the grant's
  account-level scope, broader than the bridge's pinned `primary` behavior.
  The value never leaves the credential store except into the bridge process
  environment at spawn; the ceremony's M13-pattern scan covers all three JSON
  components and a captured live access token.
- **Injection surface**: third parties can place events on a primary
  calendar by invitation, so `list_events` observations are genuinely
  attacker-writable text. Containment is the existing stack — untrusted
  observation envelope, secrets scan with token redaction, §0.2's rule
  that no context content can name a host/command/policy, ingestion
  dormant — but this is a standing channel, recorded as a RISKS row.
- **No third-party messaging**: no attendees field exists in any schema
  and `sendUpdates=none` is pinned in the bridge, so no write can cause
  Google to email anyone.
- **SSRF/egress**: the bridge speaks only to the two argv-pinned Google
  origins, follows no redirects, and takes no URL-shaped argument at all.
- **Model cannot widen scope**: calendar id, origins, and scopes are
  argv/consent-time facts; drift machinery still hashes the catalog even
  though an in-repo bridge only changes via image rebuild.

## 7. Alternatives rejected

- **Community Google Calendar MCP servers** (Node): broad surfaces
  (delete, attendees, multi-account, free-busy), a runtime not in the
  image, and §6.4 makes vetting the binary the operator's burden — a
  ~400-line auditable bridge is the cheaper ratification.
- **First-party ratified tool** à la `create_reminder`: re-opens the
  Phase 4 §6.5 closed list; Phase 5 exists precisely so integrations do
  not require bespoke provider services.
- **Hosted/HTTP MCP endpoint for Google APIs**: none official; any
  third-party one would hold the OAuth grant outside operator custody.
- **CalDAV**: heavier auth path to the same data, with none of the
  idempotent-insert affordance that makes `verifiable` work here.

## 8. Acceptance tests and attach ceremony

Offline first, `tests/servers/test_gcal_bridge.py` in the existing bridge
test's pattern: argv validation (origins, single calendar); refusal
without `MCP_CREDENTIAL`; malformed credential JSON; mocked token
exchange and single 401-refresh-retry; time-window and `max_results`
caps; all-day vs. timed mapping with no timezone guessing; attendee-free
schemas and pinned `sendUpdates=none` on every write body; deterministic
infrastructure-owned create IDs; exact-match duplicate reconciliation with
mismatches reported as `event_id_collision`; output caps and `structuredContent`
shape; redaction of all three credential components *and* the derived
access token from results and errors; no redirects; no writes outside
`tools/call`.

Then the established ceremony, evidence in
`build_history/phase5/verification/LIVE_GCAL_ATTACH.md`: credential
placed root-only (0600 check), OAuth client publish-status check, add
with recorded purpose + `credential_ref` only, discovery returns exactly
the four tools sanitized, in-container containment scan (zero database
bytes, zero event rows, `credential_accessed` carries the service name
only), then confirmed live calls inside tasks: `list_events` over a real
window, `create_event` with an infrastructure-bound `event_id`, `get_event`
reconciliation of that id, `update_event` of the same event. Three new
RISKS.md rows: refresh-token expiry, invited-event injection channel,
write-scope credential theft.

## 9. What this deliberately does not touch

No spec text changes. No stop-line amendment. No Phase 7 path: calendar
observations are transient untrusted task evidence and create no memory.
No change to `create_reminder`, `web_search`, `web_fetch`, or any
existing policy. `[egress].allowed_hosts` is untouched (stdio dispatch
records `local-process`; the bridge's own two origins are the operator's
§6.4 vetting burden, as with Exa).

## 10. Ratified v1 choices

1. Reads and writes ship together under the narrow
   `calendar.events` OAuth scope.
2. No `delete_event` in v1. Adding one requires a new ratification and
   ceremony.
3. The bridge accepts only `--calendar primary`; calendar selection is never
   a tool argument.
4. Every tool retains confirmation-always in v1. Read relaxation, including
   for scheduled agenda tasks, requires a later evidence-backed decision.
