# Live Verification — Exa Attach and Credential Flow

- **Verified:** 2026-07-19, against the production container (`nous`), the
  live database, the live generation model, and the real `api.exa.ai`
  endpoint
- **Verdict:** complete — attach, credential containment, and confirmed
  live calls of both tools green; the document-content limitation surfaced
  here was superseded by the ratified and live-verified token-redaction repair
- **Server:** `mcpsrv_ca1f5842`, stdio, `/usr/local/bin/python3.12
  /app/servers/exa_bridge.py --base https://api.exa.ai`,
  `credential_ref: exa-api-key`

## Ceremony evidence

| Playbook element | Evidence |
|---|---|
| Credential placed operator-side | `exa-api-key` materialized into the root-only file store via the Bitwarden workflow; harness refused it at mode 644 until tightened to 600 (owner-only check working as specified) |
| Add with recorded purpose + credential reference | `mcp_server_added`; row stores `credential_ref: exa-api-key` — the reference, never the value |
| Enable → discovery | CLI `test`: exactly `search` and `get_contents`, read-only annotations, sanitized schemas |
| Credential-flow scan (M13 pattern) | In-container scan with the value never leaving the container: key absent from all 4,984,832 bytes of `harness.db`, zero `events` rows contain it, `credential_accessed` events carry the service name only |
| Confirmed `tools/call` inside a task | Task `task_4b96ea28`: `mcp.exa.search` parked `requires_confirmation: true`, executed after CLI confirmation against the real API, `completed` with real results. Task `task_f7a52c65`: `mcp.exa.get_contents` of example.com, confirmed, `completed` |
| Real result | Search returned real result sets for "sqlite WAL checkpoint starvation" (top hit sqlite.org/wal.html); get_contents reported "# Example Domain" |

## Resolved limitation — long-document fetches vs. the entropy detector

`get_contents` of `https://sqlite.org/wal.html` — an ordinary public
documentation page — failed `secret_detected: high_entropy` twice
(deterministically): some token in the page text exceeds the detector's
4.5 bits/char threshold, and single-document observations fail whole by
recorded design (only list-shaped results get per-item redaction). The
task was cancelled and the ceremony element completed against a clean
page. Consequence: `mcp.exa.get_contents` and `mcp.firecrawl.scrape` will
fail closed on any page containing one dense token (minified script
fragments, long URLs, hashes in text). Fail-closed is the specified
posture — no secret can flow — but the utility gap was real. The candidate
amendment was subsequently ratified and implemented: tool observations replace
matched spans with `[REDACTED]`, re-scan, and fail whole above the configured
density cutoff or if any match remains. Live task `task_a40e91f6` fetched this
same WAL page successfully with one `high_entropy` replacement and reported
real content; `task_81f0a8ea` supplied the zero-redaction clean control. Full
evidence is in `LIVE_TOOL_TOKEN_REDACTION.md`.

## Trial clock

Attachment on 2026-07-19 starts the recorded keep/drop protocol: a 20-query
comparison against ratified `web_search`, operator-judged per query, with
the decision recorded in `DECISIONS.md` by **2026-08-02** (two weeks). Exa
loses or ties → server removed (attach record stays, marked
trialed-and-removed). Both tools remain confirmation-required; any
relaxation is a separate operator decision after the trial.
