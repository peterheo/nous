# Gmail MCP Bridge Implementation

Date: 2026-08-06

## Scope

The operator directed read access to Gmail, reusing the calendar's OAuth
arrangement, and asked for the provider bridge and its MCP tools only.

- `servers/gmail_bridge.py` is a standalone stdlib-only newline JSON-RPC stdio
  server, included by the image's existing `COPY servers ./servers` step. It
  imports the shared `http_bridge` and `stdio_mcp` modules and no `harness`
  code, exactly as the other bridges do.
- Its catalog is exactly `list_messages` and `get_message`. Both are reads;
  there is no send, modify, trash, or label tool, and no write path exists in
  the file. Annotations advertise `readOnlyHint` and do not alter Nous policy.
- `--api-base`, `--token-base`, and the literal `--user me` are argv-pinned.
  No tool argument can choose an origin or a mailbox: the reachable mailbox is
  whichever account the credential belongs to.

No production credential, `mcp_servers` row, tool policy, ingest source, or
memory path was created. Live attachment remains a separate operator ceremony,
as it did for the calendar.

## OAuth and network boundary

`MCP_CREDENTIAL` must be exact JSON with `client_id`, `client_secret`, and
`refresh_token` — the same three-field shape the calendar bridge takes, from
the same Google OAuth client, but a **separate** refresh token consented to
`gmail.readonly` alone. Google binds granted scopes to the refresh token, so a
single token consented to both scopes would hand the calendar bridge mailbox
authority and the mail bridge calendar authority. Two tokens keep each bridge
holding only what it needs.

The exchange, caching, and retry logic mirrors `gcal_bridge.py`: a fixed
`/token` endpoint, the access token in process memory only, refresh before
expiry, and one forced refresh/retry after an API 401. `http_bridge.py` names
authentication as what stays in the provider adapter, so the duplication is
deliberate rather than an oversight; extracting a shared `google_oauth` module
would mean editing the live calendar bridge and was left as a follow-up.

The API surface calls only fixed Gmail v1 paths under the argv origin. As with
the calendar, this bridge dials Google directly from its own process rather
than through `harness/tools/egress`, so no `[egress].allowed_hosts` entry is
involved — the origin pin in argv is the boundary.

## Observation boundary

`format=metadata` is the request-side half of the body prohibition, and the
projection is the enforcing half: `_project_message` names every field it
emits, so anything else Google returns — `payload.body`, `parts`, an
`attachmentId` — is dropped rather than passed through. A provider that
answers with more than was asked for changes nothing.

Six fields can leave a listing: `message_id`, `thread_id`, `from`, `subject`,
`received_at`, and `label_ids`. `get_message` adds `to`, `cc`, and Gmail's own
short `snippet`.

Four consequences of that split are deliberate:

- **The listing carries no snippet.** Since the 2026-08-15 completeness
  repair, the gateway recognizes exactly this fixed six-field projection and
  redacts an unsafe known field in place, naming it in `redacted_fields`,
  rather than erasing the whole matching row. It also reproduces the final
  JSON-wrapper scan per field because punctuation can push a value across the
  entropy threshold only after serialization. The exception does not accept
  any expanded shape: an unknown field still takes the generic whole-row
  fail-closed path. A snippet remains arbitrary sender-controlled prose and
  stays behind the separately confirmed one-message `get_message` read. This
  is the same minimization principle that removed prose from the calendar
  listing after `task_e1b96871`.
- **`received_at` comes from `internalDate`, not the `Date` header.** The
  header is sender-supplied free text whose format varies and which can be
  absent or false; `internalDate` is Google's own receipt time, normalized
  here to an RFC 3339 UTC instant so no caller parses a date out of prose.
- **Spam and trash are excluded at the provider** (`includeSpamTrash=false`)
  rather than filtered afterwards, so their content never enters the process.
- **Updates is an explicit per-call opt-in.** Primary remains the default
  complement of Promotions, Social, Updates, and Forums. The strict boolean
  `include_updates`, false by default and invalid without a query, removes only
  the Updates exclusion. Promotions, Social, and Forums remain provider-
  excluded. This admits transactional confirmations that Gmail machine-labels
  Updates without turning the default listing into an all-mailbox read; the
  argument is visible at the existing confirmation gate.

Every result is rendered as both text and `structuredContent`, so `mcp_result`
reaches the harness as a walkable object and an `mcp_result.<field>` criterion
can resolve — the defect that made calendar writes unverifiable in
`task_5c3dc0b5`.

Redaction covers a dynamic secret set — client id, client secret, refresh
token, and the live access token once one exists — recomputed per call and
applied to results and error strings alike.

## Completeness

A Gmail listing is two request kinds: an id page, then one metadata read per
id. `_list_message_ids` follows `nextPageToken` up to `MAX_PAGES`, requests one
id past the caller's limit so truncation is observed rather than inferred, and
returns a `truncated` flag beside the results. `truncated: false` is an
affirmative claim that nothing was left out. This is the invariant a
single-page calendar read broke when a week-long window was answered with its
first four days and Friday was reported empty.

The per-id read is why `MAX_MESSAGES` is 50 and the default 25: a listing
costs one request per message, so the ceiling is a latency budget as much as a
size one.

The 2026-08-15 reservation-discovery repair also made the caller-facing search
semantics explicit. Space-separated bare terms are Gmail literal AND terms;
reservation discovery therefore uses the explicit multilingual OR
`(reservation OR reserva OR booking) newer_than:14d`, limit 50, with Updates
opted in. If that listing is truncated, the catalog names the supported
absolute split syntax `after:YYYY/MM/DD before:YYYY/MM/DD`, and split coverage
is required before claiming nothing matched. This does not make snippets
available in bulk.

## Tests

Three cases in `tests/contract/test_provider_bridges.py`, over the directory's
budget by the amount noted in its module docstring:

- the request half — id page excludes spam and trash at the provider, the
  per-id read asks for `format=metadata`, the bearer header carries the access
  token, and no refresh token appears in any request;
- the projection — a message whose payload smuggles a body, a part, and an
  `attachmentId` yields none of them in either rendering, the listing's field
  set is exactly the six, and `received_at` is the normalized `internalDate`;
- completeness — a query followed to exhaustion reports `truncated: false`,
  and one stopped at the bridge's own bound reports `true`.

575 offline tests pass; `ruff check` and `ruff format --check` are clean.

The 2026-08-15 follow-up extends the category contract to prove the default
still sends all four exclusions, the Updates opt-in removes exactly one, a
non-boolean opt-in and an opt-in without a query fail before transport, and the
500-character catalog description carries the complete reservation recipe.
The current repository gate is 692 passed with 10 live tests deselected; the
isolated provider contract is 47 passed and the security suite is 119 passed.

## What was not built

- **No ingest source or adapter.** Mail metadata cannot become durable memory:
  `harness/ingest/adapters.py` has no projection for this shape, and
  `0006_ingest.sql` has no `source_type` that fits. Both are Phase 7 work with
  their own decision.
- **No MCP registration.** The `mcp_servers` row, credential placement,
  per-tool policy, snapshot ack, and the live read ceremony are operator acts.
