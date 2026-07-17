# Phase 4 Brave Search Worker Verification

- **Verified:** 2026-07-17
- **Worker tests:** 6 passed
- **Phase 4 external Python tests:** 30 passed
- **Full offline Python suite:** 209 passed, 2 live tests deselected
- **Ruff lint and format:** 98 files clean
- **Deployment:** `nous-search.nous-provider.workers.dev` live; health HTTP 200
- **Worker bearer:** Cloudflare secret and macOS Keychain value synchronized
- **Brave API secret:** configured as a Cloudflare Worker secret
- **Direct live search:** HTTP 200 with eight normalized results
- **Nous live task:** `task_c894e16a` completed with one tool call
- **Verdict:** implementation, deployment, and end-to-end Brave search complete

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Worker authentication | missing and incorrect Bearer values return 401 before upstream access |
| Brave credential isolation | request uses `X-Subscription-Token`; normalized output contains no secret |
| Query bounds | missing, over-400-character, and over-50-word inputs are rejected locally |
| Result minimization | response is limited to eight records and capped title/URL/snippet fields |
| Failure sanitization | upstream non-success and thrown requests produce bounded 502 JSON |
| Cache/log posture | all responses set `no-store`; Wrangler observability is disabled |
| Exact routing | search and reminder registry entries bind distinct allowlisted hosts |
| Single search charge | each search action generates exactly one provider transport request |
| Provider failure semantics | HTTP status 300 or greater returns a failed Nous tool receipt |
| Cloudflare deployment | Wrangler deployed `nous-search`; public `/health` returned 200 and `no-store` |
| Direct provider query | Keychain-authenticated query returned eight normalized Brave results |
| End-to-end Nous task | `action_5b54631d` disclosed the query to the exact Worker host and persisted an HTTP 200 receipt |

The completed task reported `Overview · Cloudflare Workers docs` at
`https://developers.cloudflare.com/workers/`. It used four decisions, one tool call, no confirmation,
and no retry. The receipt contains normalized search output and no credential value.
