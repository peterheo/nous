# Phase 4 Vikunja Reminder Adapter Verification

- **Verified:** 2026-07-16
- **Adapter cases:** 13 passed
- **Adapter Ruff lint and format:** clean
- **Current full Nous suite:** 199 passed, 2 live tests deselected
- **Current full Nous Ruff check/format:** 97 files clean
- **Compose interpolation and schema:** valid with fixture secrets
- **Operations shell syntax:** valid
- **Verdict:** implementation complete; Ubuntu deployment and live Nous test pending

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Bearer authentication | unauthenticated reminder lookup returns 401 |
| Request binding | mismatched header/body idempotency keys return 422 with no provider call |
| Tailscale mount compatibility | prefix-stripped POST and lookup routes pass over a real local HTTP server |
| Exact time | offset RFC3339 input normalizes to the corresponding UTC due date and reminder |
| Provider translation | Vikunja client test proves `PUT /api/v1/projects/1/tasks` and scoped bearer header |
| Same-intent replay | two calls create one provider task and return the same receipt |
| Changed-intent conflict | key reuse with different content is rejected without another provider call |
| Pending recovery | an existing marker completes a pending ledger row without creation |
| Ambiguous response | simulated accept-then-disconnect recovers one task and performs no second create |
| Missing-ledger recovery | marker scan reconstructs a completed ledger receipt |
| Provider outage | lookup returns the `processing` contract instead of falsely claiming absence |
| Persistent operations | Compose binds an ignored SQLite volume; backup uses SQLite's backup API |
| Secret-safe build | `.dockerignore` excludes `.env`, data, backups, secrets, and Git metadata |

The local Docker daemon was not running, so the image could not be launched on the development Mac.
The Dockerfile uses the official pinned `python:3.12.13-slim-bookworm` image and Compose validates;
the real image build, container health check, Tailscale route, and end-to-end Nous confirmation must
be verified on the Ubuntu deployment host after pull.
