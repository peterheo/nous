# Live Verification — Google Calendar Attach

- **Started:** 2026-07-20, against the production `nous` container and live
  MCP registry
- **Status:** enabled and read-verified — deployment, registration, OAuth,
  credential/access-token containment, discovery, confirmation, and a real
  `list_events` call are green; mutation calls remain deliberately pending
- **Server:** `mcpsrv_9b5590d8`, stdio, `/usr/local/bin/python3.12
  /app/servers/gcal_bridge.py --api-base https://www.googleapis.com
  --token-base https://oauth2.googleapis.com --calendar primary`,
  `credential_ref: gcal-oauth`

## Remediation evidence

The reported integration failure was an attachment/deployment gap, not a
bridge implementation failure:

- the running image did not contain `/app/servers/gcal_bridge.py`;
- the live MCP registry contained no `gcal` server row; and
- `/secrets/gcal-oauth` was not present in the container mount.

The bridge's loopback-only acceptance suite passed all 11 tests. The current
image was rebuilt and the `nous` service recreated; the deployed bridge SHA-256
then matched the tested source (`950139cedc36968e4602da254a9e93eb9512e6957c18116bb10f71edca1d7898`).
The API health check returned `{"status":"ok"}`, and an in-container stdio
handshake exposed exactly `list_events`, `get_event`, `create_event`, and
`update_event` without accessing a credential or making a Google request.

The server was registered disabled with the reviewed purpose and
`credential_ref` only. Policies record the specified data categories;
`create_event` is `verifiable` through `get_event(event_id)`. All four tools
retain the default confirmation-always policy, and the other three retain the
default transactional receipt. No secret value was supplied or persisted.

## First credential attempt

On 2026-07-20 the operator placed the three-field credential. Its initial mode
was `0644`; the harness would have refused it, and the mode was tightened to
owner-only `0600` before enablement. Enabling and the CLI discovery test
succeeded with exactly four tools.

Confirmed read-only task `task_b0af6132` then exercised
`mcp.gcal.list_events` for 2026-07-20 through 2026-07-27. The action parked for
confirmation with only `query time range` disclosed, then failed safely with
`token_http_error:401`. A controlled token-endpoint diagnostic returned
`unauthorized_client: Unauthorized`; all three fields had the expected shapes,
which narrows the fault to an invalid OAuth client secret or a refresh token
created for a different client. The server was disabled again after the test.

Containment remained green: the database contained zero occurrences of the
client ID, client secret, or refresh token. The single `credential_accessed`
event payload contained only `{"service":"nous-harness/gcal-oauth"}`. Google
issued no access token, so there was no derived value to scan.

A replacement credential was installed later on 2026-07-20 with mode `0600`.
The controlled token check advanced from `401 unauthorized_client` to
`400 invalid_grant`: Google accepted the replacement client authentication but
rejected the refresh token. This is consistent with a refresh token issued to
a different OAuth client (including Playground's default client) or an already
revoked/invalid token. The server stayed disabled and no Calendar request was
made. A repeat containment scan found zero database occurrences of all three
replacement values.

## Successful credential and live read

The operator replaced only the invalid grant with a refresh token tested under
the same Web OAuth client. A controlled exchange returned HTTP 200, a one-hour
access token, and exactly the
`https://www.googleapis.com/auth/calendar.events` scope. The server was enabled
and repeat discovery returned the same exact four-tool catalog.

Confirmed task `task_80eaf396` called `mcp.gcal.list_events` for 2026-07-20
through 2026-07-27. It parked with `requires_confirmation: true`, disclosed
only `query time range`, and executed only after confirmation. The real Google
call completed with 24 retained events, one result removed by the existing
observation redactor, and no output truncation. No Calendar mutation occurred.

The MCP action receipt is green, but the enclosing agent task later exhausted
its consecutive-failure budget after four invalid `agent_decision` JSON
outputs while trying to synthesize the 24-event answer. A smaller follow-up
task never reached MCP because its generated plan was rejected by the existing
`P2_EVIDENCE_REQUIRED` validator. These are agent planning/structured-output
failures outside the Calendar transport; this record claims the confirmed MCP
read, not a green natural-language task completion.

The final containment scan checked the three credential fields and a freshly
derived live access token against every database byte: all four occurrence
counts were zero. Both `credential_accessed` events for this service had the
exact service-only payload `{"service":"nous-harness/gcal-oauth"}`.

## Remaining ceremony

The server is enabled and the read path is live. Completing the full original
ceremony still requires separately confirmed `create_event`, `get_event`, and
`update_event` calls against a disposable event, including reconciliation of
the caller-supplied ID. No live Calendar mutation is claimed here.
