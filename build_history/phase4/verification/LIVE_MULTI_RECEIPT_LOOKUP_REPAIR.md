# Live multi-receipt lookup repair

Date: 2026-07-27

## Failure

`task_a29ecb59` held successful HTTP and MCP receipts but failed with repeated
completion refusal. Criteria were evaluated against only the newest receipt,
so a provider envelope change made earlier paths appear absent.

## Deployed verification

- Commits: `a1b67da`, `5189f25`
- Rebuild: `docker compose up -d --build nous`
- Exact goal: `Hi Nous, what's the weather for Friday like?`
- Clean task: `task_fb9c6ca9`
- Terminal status: `completed`
- Plan: all 4 steps `completed`
- Spent: 11 steps, 5 tool calls, 1 recovered tool failure, 0 revisions
- Tool path:
  `get_current_time` → `next_occurrence` → `web_search` →
  failed-closed `mcp.firecrawl.scrape` → successful
  `mcp.exa.get_contents`
- Result:
  `This Friday, July 31st in Falls Church, VA, the forecast calls for partly
  sunny skies with a high of 87°F and a low of 68°F. There's an 18% chance of
  precipitation, so it should be a relatively clear and warm day.`

The task used the production API, durable queue, live web-search provider,
confirmation gates, both MCP fallback paths, criterion validation, and final
answer generation. This was not a direct tool probe.

## Offline verification

- `819 passed, 2 deselected`
- `ruff check .` passed
- `ruff format --check .` passed
