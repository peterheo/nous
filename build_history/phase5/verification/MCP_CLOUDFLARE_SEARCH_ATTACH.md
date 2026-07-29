# Cloudflare search worker attached as MCP (2026-07-29)

Operator-directed. Fifth MCP server; `mcp.cloudflare.search`.

## What it fronts

`https://nous-search.nous-provider.workers.dev/search?q=` — the same worker the
built-in `web_search` tool has always called. The built-in is unchanged and
still registered.

## Verified ceiling, recorded before building

Stored receipts (`action_1a3e342a`) and the live endpoint agree: 8 results,
per-result keys exactly `{snippet, title, url}`. No `published_date`, no score,
no crawl time. The attach was requested to improve result quality; it cannot,
and this was stated to the operator twice before proceeding — once predicted,
once wire-verified. `mcp.exa.search` remains the only search tool returning
`published_date`.

## Ceremony

| Step | Result |
|---|---|
| `mcp add cloudflare` | `mcpsrv_eb78ebc4`, `enabled=false` |
| `mcp enable cloudflare` | enabled — `_specs` refuses to build tools for a disabled server, so enable precedes test |
| `mcp test cloudflare` | one tool `search` discovered, schema as written |
| `mcp policy cloudflare search` | `confirmation always`, `receipt transactional`, data category "search query" |
| `mcp ack cloudflare search` | snapshot `df420c74…` acked |
| live call via manager | `is_error=False`, 3 real results returned |

Credential: `credential_ref = web_search`, reusing the existing
`/secrets/web_search` secret. No new secret created, no config change.

## SSRF posture

Nil surface by construction. The tool takes `query` and `num_results` only —
no URL argument — and the bridge only ever requests `{--base}/search` with the
origin pinned in argv by `base_origin`. Unlike `scrape`/`get_contents` there is
nothing for a caller to point elsewhere.

## Defect found live and fixed mid-ceremony

The worker returns **403** to urllib's default `Python-urllib/3.12` agent with a
valid bearer token; the same token with an explicit agent returns 200 and 2366
bytes. Cloudflare bot protection, invisible to the other bridges because they
front `api.exa.ai` and a loopback Firecrawl. The bridge now sends
`user-agent: nous-search-bridge/1.0`, asserted in a contract test. First place
to look the next time a bridge sees an unexplained 403.

## Integration guard

`mcp.cloudflare.search` added to `_SEARCH_TOOLS` in the same commit. Omitting
it would have reproduced `task_0a92419c` exactly: a search step with no
content-fetch fallback and no legal next move. The parametrized fetch-fallback
test now derives its cases from `_SEARCH_TOOLS`, so a future search tool is
covered without anyone remembering to add it.

## Accepted costs

- A confirmation prompt per call (MCP defaults to `always`); the built-in
  `web_search` remains confirmation-free and in place.
- No `parallel_safe` grant on MCP specs, so this path cannot join a parallel
  read batch while `web_search` can.
- Envelope moves to `latest.output.mcp_result.results`.

## Tests

Three contract functions: request carries the query and a bearer header with an
explicit agent and no credential in the URL; response normalizes to the
observation shape with `structuredContent` mirroring the text and unknown
upstream fields ignored; result count capped and out-of-range rejected.
`FakeProvider` gained GET handling. `496 passed, 6 deselected`. Ruff clean.

## Not done

No live agent task has exercised `mcp.cloudflare.search` through the planner
and a real confirmation. That remains owed, as with the day's other repairs.
