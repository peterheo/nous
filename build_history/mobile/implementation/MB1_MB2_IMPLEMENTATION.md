# MB1–MB2 — Auth hardening, scope classing, session discovery (2026-08-07)

The harness half of `BUILD_SPEC_MOBILE.md`, built the day the spec was
ratified out of `drafts/`. MB3–MB5 (the `nous-mobile` repository) are not
started; MB3's own gate is these two milestones being green, which they now
are.

## MB1 — Auth hardening and scope classing

**What the system can now do.** Enforce the bearer token on every route
regardless of bind address, and hold a second credential class that reaches
exactly ten routes.

**What must never happen.** A device credential reaching a management
surface, or learning that one exists.

Built:

- `[server].require_bearer` (`"auto"` | `"always"`) and
  `[server].companion_token_env` / resolved `companion_token`
  (`harness/config.py`). `"auto"` is the shipped default and is the M2 rule
  unchanged; `"always"` is what a `tailscale serve` deploy needs, because the
  proxy reaches the localhost bind and the bind address therefore stopped
  describing who can reach the process.
- One authorization guard (`harness/api/dependencies.py`). The app mounts it
  once, so operator-only is structural: a route is companion-reachable only
  by appearing in `COMPANION_ROUTES`, and a route added later is operator-only
  without anyone remembering to make it so. Classing keys on the matched
  route's *path template*, not the request path, so no id can smuggle a match.
- Out-of-scope refusal is `404 {"detail":"Not Found"}` — Starlette's own
  response for a path that matches no route, asserted byte-for-byte against a
  probe of a genuinely absent path across all 53 operator routes.
- Both credential classes compare through one `hmac.compare_digest` call.
  There is exactly one token comparison in the codebase.
- Three startup refusals (`harness/api/services.py`): `"always"` with no
  operator token; a companion token without `"always"`; and a
  `companion_token_env` naming an unexported variable. The third is not in
  §4's list and was added because the expected credential would otherwise be
  the string `"Bearer "`, which a request can present literally.

**Removed, not guarded:** `/openapi.json`, `/docs`, and `/redoc`. FastAPI
mounts these as plain Starlette routes, outside the app-level dependency
chain, so they served the full API schema to any caller with no token at all
— including today, on a deploy whose `host` is the tailnet name. A schema
listing every management route is precisely what companion classing
withholds, and nothing in the harness or the CLIs consumes it, so the surface
is deleted (`openapi_url=None`) rather than given a guard to get wrong.

## MB2 — Session discovery

`GET /sessions?limit=` → `[{session_id, created_at, updated_at, title}]`,
newest activity first. `updated_at` is the session's `last_active_at` under
the field name §5.2 gives the client. Title is derived, never stored: latest
summary, else the opening user turn truncated to 80 characters, else `""`.

Scoped to the configured default partition (`[lifecycle].partition_default`),
matching `sessions.most_recent`. The draft predates Phase 8; §6.4 makes
crossing a partition an operator act, and this listing is reachable with a
companion credential, so no partition parameter is offered. All SQL is in
`harness/store/sessions.py`; the route is a new
`harness/api/routers/sessions.py`, and no schema changed.

## How it fails halfway through

Nothing here is stateful. The one recovery question MB2 raises is the write
race multi-device resume makes ordinary, and the answer is the existing §5.1
optimistic lock: a commit built on a transcript version the generation did
not observe is refused, the client gets a 409, and nothing partial lands.
Pinned by test rather than changed.

## Tests

Placed by invariant area rather than by milestone (`tests/mb1/`, `tests/mb2/`
in §3 predate the 2026-07-21 suite doctrine; recorded as deviation 1 in the
ratification entry).

| Where | Covers |
|---|---|
| `tests/security/test_companion_scope.py` (5) | The table equals §5.1; every route is classed; 53 operator routes are byte-indistinguishable from absent; all 10 classed routes are reachable; the schema is served to nobody; three unsafe configurations refuse to start |
| `tests/integration/test_request_flow.py` (+4) | `"always"` enforces on a localhost bind, prefix tokens included; `"auto"` golden — a localhost deploy is exactly as it was; `/sessions` shape and limit cap; two clients, one 409, one transcript |
| `tests/store/test_sessions.py` (+1) | Activity ordering, all three title derivations, partition scoping, truncation, limit |

`tests/security/CLAUDE.md` gains invariant 9 and 5 budget;
`tests/integration/CLAUDE.md` gains invariants 12 and 13.

Full offline suite: **599 passed, 6 deselected**. `ruff check .` and
`ruff format --check .` clean.

## Not done here

- No live verification. The scope probes from a second tailnet device, the
  401-tokenless probe, and the revocation drill are MB5's ceremony, and the
  deployed `config.toml` still reads `require_bearer = "auto"` with no
  companion token — MB1 ships dormant in exactly the way the phase work does.
- No provisioning CLI. §8 lands the QR subcommand in MB3.
- No SSE streaming (§9, deferred to v1.1).
