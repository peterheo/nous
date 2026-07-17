# Phase 4 Brave Search Worker Implementation

## Purpose

Provide the concrete service behind Phase 4's already-ratified `web_search` contract. This is
post-M16 provider infrastructure, not M17 and not a Phase 4 Part II activation.

## Implementation

- Added a dependency-free Cloudflare Worker with public `GET /health` and bearer-protected
  `GET /search?q=...` routes.
- The Worker validates non-empty Brave-compatible queries with 400-character and 50-word limits,
  calls the official Brave web-search endpoint, and keeps `BRAVE_API_KEY` exclusively in a Worker
  secret.
- Search output is reduced to at most eight records with capped title, URL, and snippet strings.
  Provider-only fields and secrets never cross the Worker boundary.
- Responses are JSON with `Cache-Control: no-store`; Worker observability is disabled. Upstream
  network, HTTP, and JSON failures return bounded sanitized errors.
- Nous configuration now supports distinct exact `search_host` and `reminder_host` values, each
  enforced against the process-snapshotted egress allowlist. A migration fallback preserves the
  existing first-host behavior when a provider field is empty.
- The gateway now marks external HTTP status 300 or greater as `provider_http_error`, preventing a
  failed Cloudflare or Brave response from satisfying an observational completion criterion.
- The operator runbook covers Wrangler authentication, interactive secret entry, Worker deployment,
  Keychain storage, exact-host configuration, health checks, and a live search probe.

## Security Boundary

Nous knows only the Worker hostname and the `nous-harness/web_search` bearer value. The Brave API
key remains in Cloudflare. The reminder adapter remains on Tailscale and is not exposed through a
Cloudflare Tunnel. Cloudflare Access is intentionally absent because its client-ID/client-secret
pair would require a broader credential contract than the gateway's existing single Bearer value.
