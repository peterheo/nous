# Phase 4 Brave Search Worker Verification

- **Verified:** 2026-07-17
- **Worker tests:** 6 passed
- **Phase 4 external Python tests:** 30 passed
- **Full offline Python suite:** 209 passed, 2 live tests deselected
- **Ruff lint and format:** 98 files clean
- **Deployment:** `nous-search.nous-provider.workers.dev` live; health HTTP 200
- **Worker bearer:** Cloudflare secret and macOS Keychain value synchronized
- **Brave API secret:** pending user-held Brave credential
- **Live search:** pending Brave secret
- **Verdict:** implementation and Worker deployment complete; Brave-backed query pending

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

The remaining live query requires the user-held Brave API credential and therefore remains an
explicit operator step.
