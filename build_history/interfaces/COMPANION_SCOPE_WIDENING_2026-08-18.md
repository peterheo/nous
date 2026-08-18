# Companion scope opens four management surfaces — record (2026-08-18)

Non-phase interface work. Authorized by `DECISIONS.md` 2026-08-18 and the
seventh `BUILD_SPEC_MOBILE.md` §0.2 amendment of the same date. Harness only;
no `nous-mobile` change.

## What changed

| Piece | Where |
|---|---|
| Route classing (production copy) | `harness/api/dependencies.py:COMPANION_ROUTES` |
| Route classing (adversarial transcription) | `tests/security/test_companion_scope.py` (`SPEC_COMPANION_ROUTES`, `OPERATOR_ROUTES`) |
| Normative scope table | `BUILD_SPEC_MOBILE.md` §5.1 |
| Stop-line amendment | `BUILD_SPEC_MOBILE.md` §0.2 item 7, and the §9 line it narrows |
| Posture notes | `CLAUDE.md`, `.claude/skills/phase-posture/SKILL.md` |

No route handler, model, store module, migration, or config key was touched.
The companion table went from 13 rows to 44.

## The rows that moved

- **Memory (12).** `GET/POST /memory`, `GET /memory/{id}/provenance`,
  `PATCH`/`DELETE /memory/{id}`, `POST /memory/{id}/confirm`, `/lifecycle`,
  `/partition`, `GET /core-memory`, `GET /core-memory/pending`,
  `PUT /core-memory`, `POST /core-memory/approve`.
- **Ingestion (6).** `GET/POST /ingest/source`,
  `PUT /ingest/source/{id}/tools`, `POST /ingest/source/{id}/disable`,
  `GET /ingest/review`, `POST /ingest/review/{id}/resolve`.
- **Grants (5).** `GET /grants`, `GET /grants/eligibility`, `POST /grants`,
  `POST /grants/{id}/revoke`, `POST /grants/{id}/reinstate`.
- **Lifecycle and initiative review (8).** `GET /lifecycle/report`,
  `GET /lifecycle/digests`, `POST /lifecycle/digest/{id}/resolve`,
  `GET /initiative`, `GET /initiative/inbox`,
  `POST /initiative/inbox/{id}/read`, `POST /initiative/mute`, `/unmute`.

## The rows that deliberately did not

Asked which surfaces and at what posture, the operator chose all four and full
management. The exclusions are therefore where the amendment does its work, and
each one is an act that forfeits or confers standing authority rather than
managing state:

- `POST /grants/corrections` — recording a correction suspends a live grant and
  resets its evidence window. This is the same act `POST /feedback/{id}/escalate`
  was held back for on 2026-08-16, and it is held back for the same reason: a
  device is where notes get filed, not where earned authority gets forfeited.
- `POST /initiative/classes` and the class mute, unmute, and retire routes — a
  ratified class is a standing licence to speak unprompted. The *inbox* is
  review; the class list is governance.
- `/mcp/*`, `/code/*`, `/schedule*`, `/template*`, `POST /session/{id}/partition`,
  `GET /feedback`, `POST /feedback/{id}/resolve`, `POST /feedback/{id}/escalate` —
  closed entirely, unchanged.

## The accepted cost

The companion credential is compiled into the app bundle (§4) and rides on a
phone. A stolen device now reaches human facts through `PUT /core-memory`, can
delete a memory, can register an ingestion source, and can issue a grant under
which an external mutation runs unattended. Nothing about the credential
changed to earn that; the widening is entirely in what one already-existing
secret can do. Recorded, not mitigated (`DECISIONS.md` 2026-08-18).

What did not move: the operator token still never reaches the device, there is
still one credential class on it, classing is still deny-by-default so a route
added tomorrow is operator-only, and an out-of-scope refusal is still
Starlette's own 404 byte for byte.

## Verification

`tests/security/test_companion_scope.py` — 8 passed. Its five halves are the
gate here: the two table copies agree, every served route is classed as exactly
one of companion or operator, the operator set is invisible to a companion
credential, the classed set is actually reachable with one, and the OpenAPI
schema that would enumerate both is served to nobody.

## Live verification (2026-08-18, peter-sys)

Container rebuilt and recreated (`docker compose up -d --build nous`), no tasks
in flight at the time (0 non-terminal rows of 361). Probed against the tailnet
bind with the deployed companion token:

| Request | Result |
|---|---|
| `GET /health` | 200 |
| `GET /memory?limit=1` | 200, real row |
| `GET /core-memory` | 200, version 8 |
| `GET /grants` | 200, ledger |
| `GET /ingest/source` | 200, registered sources |
| `GET /lifecycle/report` | 200, counts |
| `GET /initiative/inbox` | 200, messages |
| `POST /grants/corrections` | 404 `{"detail":"Not Found"}` |
| `POST /initiative/classes` | 404 `{"detail":"Not Found"}` |
| `GET /mcp/servers` | 404 `{"detail":"Not Found"}` |
| `GET /feedback` | 404 `{"detail":"Not Found"}` |

The four refusals are the generic body, not a typed denial — the closed surface
stays invisible to the credential that cannot use it.
