# Firecrawl and Exa MCP Bridge Implementation

Date: 2026-07-19

## Scope

Implemented Step 1 of
`build_history/phase5/planning/FIRECRAWL_EXA_INTEGRATION_PLAN.md` without
attaching either server or changing any runtime policy:

- `servers/firecrawl_bridge.py` exposes only `scrape(url)` and
  `search(query, limit<=10)` against fixed `/v1/scrape` and `/v1/search`
  paths.
- `servers/exa_bridge.py` exposes only `search(query, num_results<=10)` and
  `get_contents(url)` against fixed `/search` and `/contents` paths.
- Both are newline JSON-RPC 2.0 stdio servers compatible with the official MCP
  client already used by Nous. They advertise no server-to-client capability.
- Both use only the Python standard library, spawn no child process, write no
  file, and are included by the existing `COPY servers ./servers` image step.

## Boundary choices

- The argv base is one credential-free HTTP(S) origin. Plain HTTP is accepted
  only for a literal loopback base, supporting the local self-hosted Firecrawl
  service and offline fixture; other origins require HTTPS.
- The bridge calls only fixed vendor paths and installs a no-redirect handler.
  User page URLs remain JSON request data and never choose the bridge's network
  destination.
- Page URLs require HTTP(S), no URL credentials, and reject literal localhost
  or non-global IP targets. Firecrawl DNS/network SSRF containment remains a
  deployment gate because a stdio bridge cannot control the upstream service's
  resolver.
- Firecrawl credentials, when configured, use `Authorization: Bearer`; Exa
  requires `MCP_CREDENTIAL` and sends `x-api-key`. Upstream response bodies are
  never included in errors, and any credential repeated in a successful
  projected result becomes `[REDACTED]`.
- Scraped/content text is truncated into valid JSON no larger than 200,000
  UTF-8 bytes. Search responses retain only the planned metadata fields and
  reject an oversized projected result.

No new dependency, schema, configuration key, server row, credential, MCP
policy, or Phase 7 memory route was added. Firecrawl crawl/map/extract and Exa
similarity/research remain absent.

## Operational boundary

This commit is not a live attach ceremony. Firecrawl deployment and SSRF
probes, both MCP attach/test/confirmed-call ceremonies, Exa credential-store
scans, and the 20-query comparison remain open. The new `RISKS.md` row is
therefore `Open`, not accepted or mitigated.

## Amendment — structuredContent on search results (2026-07-19, v1.1.0)

The live Firecrawl ceremony (see
`../verification/LIVE_FIRECRAWL_ATTACH.md`) surfaced that packing all search
results into one compact-JSON text block defeats the gateway's per-result
redaction: one high-entropy result URL redacted the entire observation. Both
bridges' search tools now additionally return `structuredContent`
(`{"results": [...]}`, mirroring the text exactly), which the production
client already surfaces and the gateway already filters per item.
Single-document tools (`scrape`, `get_contents`) intentionally remain
text-only. Tool catalogs, caps, redaction, and dispatch shapes are
unchanged; the 13-test suite gained structured/text-mirror and
no-structured-on-single-document assertions on both the raw-subprocess and
SDK-client paths.
