# Exa Contents Live-Crawl and Side-Channel Repair

## Problem

`task_64b8ac4a` (2026-07-31, "can you find me more roles, but ones that are remote?") failed
`mcp.exa.get_contents` three times in six minutes — 18:02, 18:21, 18:33 — each with
`{"reason": "mcp_tool_error", "tool_id": "mcp.exa.get_contents"}` and a receipt reading
`{"mcp_result": "upstream_invalid_shape"}`. Nothing about the responses was invalid. Two
defects, the second of which hid the first.

1. **The live crawl was mandatory, not preferred.** `tool_get_contents` sent
   `maxAgeHours: 0`, added 2026-07-27 after a three-month-old AccuWeather page was read as
   today's forecast (`task_e3d5d58e`). That parameter does not prefer a fresh crawl, it
   requires one: any page Exa cannot crawl at call time fails, even when Exa holds usable
   text for it. Probed live against `api.exa.ai` for both failing URLs — both returned full
   text with `livecrawl: "preferred"` or with the parameter omitted. One of them,
   `aijobs.ai/job/software-engineering-manager-full-stack`, had been returned by
   `mcp.exa.search` two calls earlier: the same provider indexed the URL it then refused to
   fetch.

2. **A per-item error was reported as a bad shape.** Exa answers a fetch it could not perform
   with HTTP 200, `results: []`, and the reason in a sibling `statuses[]` array —
   `{"status": "error", "error": {"httpStatusCode": 404, "tag": "CRAWL_NOT_FOUND"}}` and
   `{"httpStatusCode": 504, "tag": "CRAWL_LIVECRAWL_TIMEOUT"}` for the two live failures. The
   bridge read only `results`, found it empty, and raised `upstream_invalid_shape`. The model
   therefore received a receipt naming neither the failure nor a legal alternative, and each
   time spent a confirmation round trip rediscovering `mcp.firecrawl.scrape`. The task
   survived (2 failures, 1 revision) but abandoned page fetching entirely and finished on
   repeated `web_search` calls, 16 of 20 steps spent.

Same class as `GCAL_LIST_PAGINATION_REPAIR.md`: a well-formed provider answer the bridge
could not read, converted into a confident false statement about what happened.

## Implementation

`servers/exa_bridge.py`, version 1.1.0 → 1.2.0.

- The request sends `livecrawl: "preferred"` instead of `maxAgeHours: 0`. Live is tried
  first and falls back to cache rather than failing.
- The staleness concern that motivated `maxAgeHours: 0` is met by observation instead of
  refusal: `_status_row` reads `statuses[0]` and the rendered result carries `source`
  (`"crawled"` or `"cached"`) beside the `published_date` the bridge already passed through.
  The tool description tells the caller to check both before answering a dated question.
- `_failure_reason` turns the side channel into `upstream_crawl_failed:<TAG>`. A tag is a
  provider string, so it is treated as an error body: only `[A-Z0-9_]{1,64}` passes
  (`_TAG_CHARACTERS`), and anything else degrades to `upstream_crawl_failed:unknown`. No
  provider free text and no credential can ride out on the reason. `upstream_invalid_shape`
  is now reserved for a response with no side channel at all — the case that really is a
  shape we do not understand.

## Audit of the other bridges

Checked every bridge under `servers/` for the same shape — reading only a happy-path key
from a 200 that also carries a per-item error channel.

| Bridge | Error channel | Verdict |
| --- | --- | --- |
| `exa_bridge.tool_get_contents` | `statuses[]` beside a 200 | **The defect.** Fixed here. |
| `exa_bridge.tool_search` | HTTP status | Clean. `contents: {text: False}` means no crawl, so `/search` has no `statuses` to miss. If text is ever requested there, this audit must be redone. |
| `firecrawl_bridge._post` | in-band `success: false` | Already handled — raises `upstream_rejected_request`. Deliberately not changed: Firecrawl's companion `error` is free text, and `http_bridge._perform` treats an upstream error body as the likeliest place for a credential echo. Naming it would need the same token allowlist and Firecrawl has no fixed tag vocabulary to allowlist. |
| `firecrawl_bridge.tool_search` | via `_post` | Clean. |
| `gcal_bridge` | HTTP status only | Clean. Google reports per-request, not per-item; pagination fixed separately in `2100a55`. |
| `search_bridge` + the Cloudflare worker | HTTP status | Clean. `deploy/cloudflare-search-worker/src/index.js` maps every upstream failure to a non-200 (`401`, `502`, `503`); `results` is always present on a 200. |
| `nous_status` | none | Clean. Local reads, no HTTP. |

## Tests

`tests/contract/test_provider_bridges.py`, two functions, both red before the change. The
module docstring records why the directory's 15-function budget is exceeded.

- `test_a_per_item_upstream_error_is_named_rather_than_called_a_bad_shape` — invariant 2,
  parametrized over the two tags seen live, a tag carrying a credential (degrades to
  `unknown`, credential absent from the reason), and an absent side channel (still
  `upstream_invalid_shape`).
- `test_a_fetch_prefers_a_live_crawl_but_reports_when_it_got_a_cached_one` — invariant 1,
  asserting both halves: the request carries no `maxAgeHours` and does carry
  `livecrawl: "preferred"`, and the observation reports `source`.

Full offline suite: 504 passed, 6 deselected. `ruff check` and `ruff format --check` clean.

## What this does not address

`livecrawl: "preferred"` leaves the freshness decision to Exa, which serves a recent cache
rather than re-crawling — all four live probes returned `source: "cached"`, including a page
crawled live twenty minutes earlier. That is the intended trade (an answer with its
provenance beats a refusal), but it means `source: "crawled"` will be rare, and nothing yet
*acts* on `source` — it is guidance to the model, not a gate. If a dated question is ever
answered wrongly from a cached page again, the next step is a temporal check in the harness
rather than a stricter request parameter, which is what failed here.
