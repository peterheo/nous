# Gmail Bridge Attach

Date: 2026-08-06
Operator-directed. Verified against the running peter-sys deployment.

## Outcome

Attached and live. The server is enabled, both tool snapshots are acked, and
confirmed live reads returned real mail metadata from the operator's mailbox
under a credential scoped to `gmail.readonly` alone.

## What the deploy carried

The operator was asked what the next rebuild should ship and chose the working
tree, so `docker compose up -d --build nous` carried more than the bridge:
`harness/initiative/`, the Phase 9 M36–M37 grants work, and **migrations 0017
and 0018 against the live database**.

This also cleared a pre-existing landmine found during the check. The live
`config.toml` already carried the `[initiative]` block while the deployed image
predated Phase 11, so `Settings.model_validate` rejected it with
`extra_forbidden` — proven inside the running container, where
`python -m harness.cli.jobs list` could not load the config at all. The API
survived only because it had been running since before that edit; any restart
would have failed at startup, with or without this work.

Before the rebuild: `systemctl start nous-backup.service` produced
`harness-20260806T200052Z.db` (43,241,472 bytes), integrity-checked and
mirrored to the second disk.

After the rebuild: migrations 18, 17, 16 applied; `standing_grants`,
`grant_usage`, `message_classes`, `initiative_state`, and
`originated_messages` exist; worker alive with zero crashes. Phase 11 is live
and dormant as recorded — `[initiative].enabled = false`, `message_classes` 0,
`originated_messages` 0, `standing_grants` 0.

Health reports `degraded` both before and after, on the same pre-existing
cause: 3 dead jobs. Untouched by this work.

## What was verified

- **The bridge runs under the deployed interpreter.** A stdio handshake inside
  the container, using the exact command and argv the `mcp_servers` row
  carries (`/usr/local/bin/python3.12 /app/servers/gmail_bridge.py --api-base
  https://gmail.googleapis.com --token-base https://oauth2.googleapis.com
  --user me`), returned `nous-gmail-bridge` 1.0.0 on protocol 2025-11-25 and
  exactly two tools: `list_messages` and `get_message`, both
  `readOnlyHint: true`, `destructiveHint: false`. No credential was touched.
- **The server row is registered and disabled.** `mcpsrv_750fca29`, transport
  stdio, `credential_ref: gmail-oauth`, `enabled: false`.

## `mcp test` on a disabled server returns 502 by design

`POST /mcp/servers/gmail/test` answers `502 MCP server connection failed`. That
is not a bridge fault and not a credential fault. `MCPManager._specs` raises
`mcp_server_removed` when the stored row is absent *or disabled*, and `connect`
reaches `_specs` through its `tools_changed` callback, so `test` cannot succeed
until the row is enabled. Confirmed directly: with the same config and a real
`MCPClient`, `client.list_tools()` returned both tools and `_specs` then raised
`RuntimeError: mcp_server_removed`. `gcal`, `exa`, and `nous-status` — all
enabled — answer the same endpoint normally.

The catalog was therefore verified by the stdio handshake above rather than
through `test`.

## The credential ceremony

`deploy/mint-gmail-token.py` performed the consent flow. Two failures on the
way, both operator-side configuration rather than code:

- `Error 400: redirect_uri_mismatch` — `http://localhost:8765/` was not on the
  client's Authorized redirect URIs.
- The console then refused `http://localhost.com:8765/` with "you are using a
  sensitive scope, URI must use https://". The cause was the typo, not the
  scheme rule: `localhost.com` is a public domain, while the literal
  `localhost` is exempt as loopback. `http://localhost:8765/` was accepted.

Consent was completed from a phone, which cannot reach this host's loopback
listener, so the script gained a `--redirect-url` path that finishes a pending
consent from the address-bar URL of the failed redirect. It re-reads the
expected `state` from the pending consent URL rather than trusting the paste.

The exchange returned `scope` exactly `gmail.readonly`; the script refuses to
write anything wider, so a token that had also carried calendar authority would
have been rejected rather than stored. `/root/nous-secrets/gmail-oauth` is
0600, root-owned, and carries exactly `client_id`, `client_secret`,
`refresh_token`. No credential component was printed at any point.

## Live verification

`nous mcp enable gmail` connected and registered both tools; `mcp ack` recorded
both snapshots (`list_messages` at `6f4dff9c…b90c5e`). Reads were then driven
through the harness's own path — `FileCredentials.fetch` for `gmail-oauth`,
then `MCPManager.call_tool` with that credential — so the OAuth refresh, the
Gmail API call, and the projection all ran for real:

- `list_messages{query: "newer_than:7d", max_results: 3}` returned 3 real
  messages with `truncated: true`, correctly reporting that more matched than
  were returned.
- Listing fields were exactly `from`, `label_ids`, `message_id`, `received_at`,
  `subject`, `thread_id` — no snippet.
- `get_message` on the first id added exactly `cc`, `snippet`, `to`.
- No `payload`, `parts`, `body`, `attachmentId`, `raw`, or `internalDate` key
  appeared anywhere in either result.
- `structured_content` mirrored the text block exactly, so an
  `mcp_result.<field>` criterion can resolve against these reads.

Per-tool policy rows were left unwritten, so both tools carry the conservative
defaults — `confirmation_policy: "always"`, `receipt_class: "transactional"` —
and no Phase 9 grant exists for either, so every agent-initiated call parks for
confirmation.

## Open

The OAuth consent app's publishing status is still unverified and unrecorded —
the same RISKS.md item left open by the calendar attach, now with a sharper
consequence. A client in **Testing** issues refresh tokens that expire after 7
days, which would silently break both Google bridges on a weekly cadence; a
**Published** one does not. `gmail.readonly` is additionally a *restricted*
scope where `calendar.events` is only *sensitive*, so the two bridges do not
necessarily face the same verification requirements. Determining and recording
the status is the remaining follow-up, and the first thing to check if these
tools start failing `token_http_error:400` about a week from now.
