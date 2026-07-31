# Verification — Exa Contents Live-Crawl and Side-Channel Repair

Live, against `api.exa.ai` and the running deployment on peter-sys, 2026-07-31.
Implementation and the bridge audit: `../implementation/EXA_CONTENTS_LIVECRAWL_REPAIR.md`.
Commit `ab5980e`; image rebuilt and container recreated at 18:45 UTC.

## 1. The failure reproduced before the change

`docker compose exec` probe of `/contents` with the payload the shipped bridge sent, for the
two URLs `task_64b8ac4a` failed on. Both returned HTTP 200 with an empty `results` and the
reason in `statuses[]`, which is exactly what the bridge reported as `upstream_invalid_shape`:

| URL | `maxAgeHours: 0` | omitted | `livecrawl: "preferred"` |
| --- | --- | --- | --- |
| `aijobs.ai/job/software-engineering-manager-full-stack` | `results: []`, `CRAWL_NOT_FOUND` (404) | 5,444 chars | 5,444 chars |
| `jobs.ashbyhq.com/litellm/e2dacd9d…` | `results: []`, `CRAWL_LIVECRAWL_TIMEOUT` (504) | 4,515 chars | 4,515 chars |

Exa held usable text for both the whole time. The first of the two had been returned by
`mcp.exa.search` earlier in the same task.

## 2. Offline

`.venv/bin/pytest -q` — 504 passed, 6 deselected. `ruff check .` and `ruff format --check .`
clean. The two new contract tests were confirmed red against the pre-change bridge (the
`livecrawl` assertion failed on `maxAgeHours` still being in the body; the three named-reason
cases failed on `upstream_invalid_shape`), then green after.

## 3. Pre-deploy, real provider, real bridge

`tool_get_contents` called directly with the repaired module and the live credential:

```text
OK   aijobs.ai/job/software-engineering-manager-full-stack   source='cached'  text_len=5444
OK   jobs.ashbyhq.com/litellm/e2dacd9d…                      source='cached'  text_len=4515
OK   jobera.com/job/apiphani-engineering-manager-b4ca4292/   source='cached'  text_len=9124
FAIL example.test/definitely-not-a-real-page-xyz            upstream_crawl_failed:CRAWL_UNKNOWN_ERROR
```

Both halves hold: the two pages that could not be read now read, and a URL that genuinely
cannot be fetched still fails — with the stage named, not as a bad shape.

## 4. Post-deploy, through the harness

`python -m harness.cli.mcp test exa` inside the container lists both tools and the new
`get_contents` description, so the deployed image is serving the repaired bridge.

`MCPManager.call_tool("exa", "get_contents", …)` with the credential resolved through
`build_credentials`, i.e. the same path a dispatched action takes:

```text
aijobs.ai/job/software-engineering-manager-full-stack   is_error=False source='cached'  text_len=5444
jobs.ashbyhq.com/litellm/e2dacd9d…                      is_error=False source='crawled' text_len=4335
```

`source='crawled'` on the second is the more informative result: `livecrawl: "preferred"`
does perform a live crawl when the provider can, and the shorter text than the cached copy
(4,335 vs 4,515) is the page as it stands now. Freshness is observed rather than demanded.

`sh deploy/check-nous.sh` after the rebuild: status ok, worker alive, crashes 0, queue
0/0/0, WAL 0 bytes.

## 5. Snapshot and drift

`mcp_tools_changed` fired for `exa` (count 2) on reconnect, as expected from the changed
tool description. No ack was required: `mcp_tool_policies` holds rows only for
`nous-status`, `gcal`, and `cloudflare`, and every one of those still matches its live
snapshot hash. Exa's input schema is unchanged — only the description and the added
`source` field in the result — so nothing an operator had ratified moved.

## Not covered

No task-level run was made against the repaired tool; the model's use of `source` and its
recovery when `upstream_crawl_failed:<TAG>` comes back are unproven in situ. The next
research task that fetches a page is the real test, and `tool_failed` events with
`reason: "mcp_tool_error"` on `mcp.exa.get_contents` are the thing to watch — they should
now be rare, and each one should carry a named tag.
