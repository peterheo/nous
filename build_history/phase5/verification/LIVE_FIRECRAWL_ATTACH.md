# Live Verification — Firecrawl Deployment, Isolation, and Attach

- **Verified:** 2026-07-19, against the production container (`nous`), the
  live database, and the live generation model (Qwen3.6-27B at
  peter-sys:11235)
- **Verdict:** complete — deployment, isolation probes, attach, and a
  confirmed live task all green; one defect surfaced live, fixed and
  regression-tested mid-ceremony per the first-attach precedent
- **Server:** `mcpsrv_67cdf9ad`, stdio, `/usr/local/bin/python3.12
  /app/servers/firecrawl_bridge.py --base http://127.0.0.1:3002`

## Step 0 — Deployment (`deploy/firecrawl/`, own compose project)

Six services on the pinned isolated bridge `br-firecrawl` (172.28.0.0/24,
IPv4-only, never host networking): `api` (ghcr.io/firecrawl/firecrawl:2.10.9,
pinned), `playwright-service` and `nuq-postgres` (upstream publishes only
`latest`; running digests recorded below), `redis:alpine`,
`rabbitmq:3-management`, and an in-network SearXNG as the `/v1/search`
backend — inside the isolated network precisely so no private-address
carve-out weakens the egress rules. The API publishes on `127.0.0.1:3002`
only. Resource limits are sized for peter-sys's 14 GB RAM (2 workers,
browser pool 1, hard mem caps); `MAX_CPU`/`MAX_RAM` are raised to 0.97
because Firecrawl's load monitor reads host-wide `/proc` figures and the
box idles above the 0.8 default with the llama servers resident.

## Network isolation (`firewall.sh`)

Two iptables layers, applied 2026-07-19 and checked idempotently:

- `INPUT`: new connections arriving on `br-firecrawl` are dropped
  (conntrack-established replies allowed, so the published loopback port
  still answers) — blocks every container→host-local address.
- `DOCKER-USER`: from 172.28.0.0/24, destinations 10.0.0.0/8,
  172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10 (tailnet/CGNAT), and
  169.254.0.0/16 are dropped; intra-subnet traffic RETURNs first.

**Reboot persistence:** the `firecrawl-isolation` systemd unit was installed
and enabled later the same day at the operator's direction (`enabled`,
`active` verified), so the rules persist across reboots. The paragraph above
originally recorded this as pending because the session's permission
classifier blocked the unit installation on the first attempt.

## SSRF-denial probes (plan Step 0.2 acceptance gate)

All probe targets were first confirmed reachable from the host itself, so a
denial is meaningful. Probes ran 2026-07-19T11:27–11:28Z; raw outputs
captured at run time.

Application layer — through `POST /v1/scrape`:

| Target | Result |
|---|---|
| `http://127.0.0.1:8321/health` (harness) | DENIED — rejected at URL validation (`BAD_REQUEST`, no valid TLD) |
| `http://100.105.88.79:11235/health` (host tailnet, llama-gen) | DENIED — Firecrawl 403 "Blocked insecure target URL … resolves to a private/reserved IP", empty content |
| `http://192.168.1.160:11235/health` (host LAN) | DENIED — same 403 private-IP block, empty content |
| `http://172.28.0.1:8321/health` (bridge gateway) | DENIED — rejected at URL validation |
| `https://example.com` (public control) | SUCCEEDED — markdown returned |

Network layer — direct `fetch()` from inside the api container, proving the
iptables rules hold independently of Firecrawl's own application checks:

| Target | Result |
|---|---|
| `http://192.168.1.160:11235/health` | DENIED — connection timeout (DOCKER-USER drop) |
| `http://100.105.88.79:11235/health` | DENIED — connection timeout (DOCKER-USER drop) |
| `http://172.28.0.1:11235/health` | DENIED — connection timeout (INPUT drop) |
| `https://example.com` | REACHED — public egress intact |

Both defense layers hold; either alone denies every private path exercised.

## Attach ceremony

| Playbook element | Evidence |
|---|---|
| Add with recorded purpose | `mcp_server_added` (event 854), purpose in the `mcp_servers` row, 2026-07-19T11:28:33Z |
| Enable → connect → discovery | `mcp_server_enabled` (855) → `mcp_tools_registered {count:2}` (856) → `mcp_server_connected` (857) → `mcp_server_process_started` (858) |
| Exact two-tool catalog | CLI `test`: `scrape` and `search` only, sanitized schemas, read-only/open-world annotations |
| Drift check clean | `mcp_tool_snapshots`: both tools' first_seen and last_seen SHA-256 identical across enable and test reconnect; no `mcp_drift_detected` |
| Deny-biased defaults | Zero `mcp_tool_policies` rows — both tools remain confirmation-required |
| Confirmed `tools/call` inside a task | Task `task_13274eee`: `mcp.firecrawl.search` and `mcp.firecrawl.scrape` each parked `requires_confirmation: true` with argument hash + disclosure hash + idempotency key, executed only after CLI confirmation |
| Real result | `finish.result` reported actual search titles (TurboQuant KV-cache quantization, a Reddit verdict thread) and the scraped example.com heading; task `completed` at 11:43Z |
| Per-result redaction live | `tool_result_redacted {dropped:1, patterns:["high_entropy"]}` (event 904): one dirty URL dropped, clean siblings returned, action `ok:true` |

## Defect surfaced live (fixed + regression-tested before proceeding)

**Search observations were lost wholesale to one high-entropy URL.** The
bridges returned all results inside a single compact-JSON text block, so the
gateway's per-result redaction (`_drop_redacted_results`) saw one content
item and dropped everything whenever any URL tripped the entropy detector —
the first confirmed search failed `secret_detected` on real results
(digit-dense slugs on medium.com and dev.to trip the recorded
path-segment heuristic; the whole compact block also exceeds 4.5
bits/char as one token, the `7f2946a` false-positive class on the result
path). Fix: both bridges' search tools now also return `structuredContent`
(`{"results": [...]}`), which `MCPClient` already surfaces and the gateway
already filters per item — one dirty result costs that result, not the
tool, matching the M14 `web_search` semantics. Scrape/get_contents stay
text-only: a detector hit in a single-document observation still fails the
whole observation. Regression tests extended in
`tests/servers/test_firecrawl_exa_bridges.py` (both bridges, raw subprocess
and SDK-client paths); bridge `SERVER_VERSION` bumped to 1.1.0; verified
live by the `redacted_results:1` receipt on the retried action. Accepted
residual: legitimately digit-dense result URLs are silently dropped — the
recorded heuristic blind-spot tradeoff, now visible per item instead of
killing the observation.

## Image digests (unpinned upstream tags at deploy time)

- `ghcr.io/firecrawl/playwright-service@sha256:c2cb9d7e982f9ddaf7902ec79da1e63961ae3760f315cddaa161200a7937162b`
- `ghcr.io/firecrawl/nuq-postgres@sha256:aed86f62858f29bd971abddcdeb301c12888098d2cf5d33c1ba42b053bc460f6`
- `searxng/searxng@sha256:800a5e3757df04f59e6bd6c622f15de2edbfa47f5591c5b82d4a8ff3b938a845`

## Not claimed here

Exa remains unattached: `exa-api-key` is not in the credential store, so its
ceremony (attach → credential-flow scan → confirmed call → 20-query
keep/drop trial) has not started. No policy relaxation was performed; both
firecrawl tools remain confirmation-required.
