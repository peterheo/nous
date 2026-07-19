# Plan: Firecrawl and Exa Integration

*Implementation status (2026-07-19): Step 1 is complete and verified offline.
Steps 0, 2, and 3 remain deliberately open: no Firecrawl deployment, Firecrawl
or Exa server attachment, credential mutation, or Exa comparison result is
claimed by the bridge implementation.*

*Written 2026-07-19, operator-directed. Governance status: **no amendments
required** — search and content-fetch are ratified capability categories, both
servers attach under the standard Phase 5 model, and everything lands
deny-biased. Ingestion of fetched content into memory is explicitly out of
scope here (that is Phase 7's write path; v1 results are transient, capped,
disclosed task observations only).*

## What each integration is for

- **Firecrawl (self-hosted)**: JS-rendered page access as a *fetch* — the
  legitimate answer to the browser-automation use cases that stay stop-lined.
  Self-hosting on peter-sys keeps page requests off third parties.
- **Exa (hosted API)**: semantic web search, attached as a **trial against
  the ratified `web_search`** (Brave worker). §7 spirit: it stays only if it
  measurably wins.

## Architecture decision: in-repo stdio bridges, not the vendors' npx servers

Both vendors ship official MCP servers in TypeScript (npx). We use neither.
Instead: two small in-repo bridges in the `nous-status` pattern —
`servers/firecrawl_bridge.py` and `servers/exa_bridge.py` — stdlib-only
(`urllib.request` against exactly one base URL each), spawn-tested, baked
into the image.

Why this wins here:

1. **No Node in the image, no npm dependency tree to audit.** The vetting
   burden for ~150 lines of our own stdlib Python is an hour; for an npm
   server it's the whole supply chain.
2. **Narrow tool surface by construction.** v1 exposes exactly what Nous
   needs (below), not the vendors' full catalogs (crawl orchestration,
   batch extract, deep-research). Fewer tools = meaningful confirmations.
3. **Credential shape is already solved.** The client injects the
   credential-store value as `MCP_CREDENTIAL` into the clean spawn env
   (`harness/mcp/client.py`); the bridge sends it as the vendor's header.
   This sidesteps Exa's hosted-MCP auth question (their remote endpoint has
   historically wanted the API key in the URL — which would put a credential
   value into the `mcp_servers.url` column, forbidden).
4. **One hardcoded egress target per bridge** (localhost Firecrawl;
   `api.exa.ai`), passed as argv by the operator — auditable in one glance.

Trade-off accepted: we track two ~150-line bridges instead of vendor
releases. Given the tool subset is stable REST calls, that cost is low.

## v1 tool surface

`firecrawl_bridge` (base URL argv, e.g. `--base http://127.0.0.1:3002`):
- `scrape(url)` → `POST /v1/scrape` (formats: markdown), title + markdown
  returned, hard-capped at the bridge (200 KB pre-cap before the gateway's
  own cap)
- `search(query, limit≤10)` → `POST /v1/search` with content scraping off —
  titles/urls/snippets only

`exa_bridge` (base URL argv `--base https://api.exa.ai`, key via
`MCP_CREDENTIAL` → `x-api-key`):
- `search(query, num_results≤10)` → `/search` with `contents: {text: false}`
- `get_contents(url)` → `/contents`, text capped as above

Explicitly NOT in v1: Firecrawl `crawl`/`map`/`extract` (site-wide crawling
is a scope decision for Phase 7 sources, not a chat tool), Exa
`find_similar` and research endpoints. Adding any of these later is a
described drift: snapshot hashes change, policies revert, re-ack required.

## Deployment steps

### Step 0 — Firecrawl service on peter-sys
1. Deploy self-hosted Firecrawl under `deploy/firecrawl/` as its own compose
   project (API + worker + Redis + its internal playwright-service), bound to
   127.0.0.1 only. It is heavyweight; it does NOT join the nous compose
   project.
2. **SSRF hardening is the acceptance gate**: Firecrawl fetches arbitrary
   URLs server-side from this box. Its containers run on an isolated bridge
   network (never host networking); verify by scraping
   `http://127.0.0.1:8321/health` and the tailnet IPs — all MUST fail —
   plus one real public URL — MUST succeed. Record outputs in the
   verification file.
3. Note the honest precedent: like the `web_fetch` Cloudflare worker,
   Firecrawl is a fetch proxy — the exact-host egress rule governs the hop
   to Firecrawl, not where Firecrawl then goes. This gets a `RISKS.md` row
   (below), not hand-waving.

### Step 1 — Bridges + tests (test-first)
1. Acceptance tests in `tests/servers/` per bridge, in the nous-status
   spawn-test pattern, against a local `http.server` fixture faking the two
   REST APIs (offline; no real endpoints in the default suite):
   handshake/list/call; cap enforcement on an oversized fixture page;
   credential never echoed in any response or error; unknown tool/method
   robustness; import-allowlist and no-write pins (urllib joins the allowed
   set for these two files only).
2. Implement both bridges; `pytest -q` + `ruff` green; Dockerfile already
   COPYs `servers/`; rebuild + redeploy.

### Step 2 — Attach ceremonies (one per server, Firecrawl first)
Per the established playbook: `cli.mcp add` with recorded purpose →
`enable` → `test` (discovery) → drift check clean → a real task through the
live model exercising each tool with confirmation → live verification
record appended to `build_history/phase5/verification/`. Exa's ceremony
additionally verifies the credential flows only via `MCP_CREDENTIAL`
(full-store and event scan, as in M13's credential tests).

Purposes to record:
- firecrawl: "JS-rendered page fetch and site search via self-hosted
  Firecrawl; content returns as capped untrusted observations."
- exa: "Semantic web search trial against ratified web_search; keep/drop
  by comparison protocol in DECISIONS."

### Step 3 — The Exa keep/drop trial
1. Fix a 20-query comparison set (real queries from recent task history +
  golden-corpus-style probes), run each through `web_search` and
  `mcp.exa.search` inside tasks, judge per-query which result set answered
  better (operator judgment, recorded per query).
2. Decision recorded in `DECISIONS.md` within two weeks of attach:
   - Exa loses or ties → remove the server (attach record stays, marked
     trialed-and-removed, evidence kept).
   - Exa wins clearly → keep; optionally then decide (operator hand, not
     default) whether its `search` relaxes to `not_required` to match
     `web_search`'s friction.

### Step 4 — Records
- `DECISIONS.md`: one entry covering both ratifications, the bridge-over-npx
  decision, and the trial protocol.
- `RISKS.md` row: "Self-hosted Firecrawl is a server-side fetch proxy:
  fetched-content egress is not exact-host-bounded (precedent: web_fetch
  worker); mitigations: isolated network with RFC1918/localhost fetch
  blocked (verified), 127.0.0.1-only API binding, capped observations,
  content never touches memory outside Phase 7's future containment.
  Revisit: any scrape reaching a private address, or Firecrawl gaining a
  public binding."
- `PROGRESS.md` paragraph per ceremony; bridges get implementation records
  under `build_history/phase5/implementation/`.

## Order and estimated effort

Firecrawl service deploy + hardening check: one sitting. Bridges + tests:
one sitting (they are nous-status-sized). Two ceremonies: an evening,
now that the playbook and its three bug fixes exist. Exa trial: two weeks
of passive use, then a 20-minute decision.

## Out of scope, named to stay honest

- Playwright/browser automation: stop-lined; unaffected by this plan.
- Any memory write from fetched content: Phase 7 (`[ingest]` remains
  dormant); when Phase 7's M27+ land, Firecrawl becomes a candidate
  *transport* for ratified sources — that binding happens under Phase 7's
  containment rules, not this plan.
- Firecrawl crawl/map/extract tools; Exa research endpoints (future drift,
  future ack).
