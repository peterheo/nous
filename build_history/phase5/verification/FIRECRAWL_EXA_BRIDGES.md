# Firecrawl and Exa MCP Bridge Verification

Date: 2026-07-19

## Offline acceptance coverage

Thirteen new tests in `tests/servers/test_firecrawl_exa_bridges.py` prove:

- real subprocess initialize/list/call behavior and the exact two-tool catalog
  for each bridge;
- a second handshake/discovery/call path through Nous's production
  `MCPClient` and official MCP SDK;
- exact REST paths, payload shapes, and Exa `x-api-key` injection;
- Firecrawl search drops scraped content and Exa search drops page text;
- successful and failed upstream responses cannot echo the credential;
- scrape/content observations remain valid JSON and at most 200,000 bytes;
- unknown JSON-RPC methods/tools and invalid bounds fail without dispatch;
- literal private Firecrawl targets are denied before dispatch;
- stdlib import allowlists, no filesystem-writing primitives, no subprocess
  import, and no dependency addition.

The fake vendor APIs are local `http.server` fixtures. The default suite makes
no connection to Firecrawl, Exa, or any other real endpoint.

## Results

- Targeted Python 3.12 container run: 13 passed.
- Full `pytest -q`: 408 passed, 2 live tests deselected; one existing Starlette
  deprecation warning.
- `ruff check .`: all checks passed.
- `ruff format --check .`: 140 files already formatted.

## Deliberately pending live evidence

No claim is made for Firecrawl deployment isolation, live SSRF denial, live MCP
attachment, credential-store/event scans, a confirmed task call, or the Exa
keep/drop comparison. Each must receive its own live verification record before
the corresponding server is considered production-attached.
