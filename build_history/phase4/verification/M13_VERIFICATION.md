# M13 Verification — External Foundation

- **Verified:** 2026-07-16
- **Milestone cases:** `pytest -q tests/m13` → 8 passed
- **Verdict:** complete

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Egress disabled by default | request denied as `egress_disabled`; `egress_denied` persisted |
| Exact HTTPS host only | HTTP, subdomain, and undeclared-host cases denied |
| Redirect and SSRF protection | redirect and loopback-resolution cases denied before use |
| Credential isolation | Keychain fetch returns to execution scope; DB/event scan contains no value |
| Registration validates disclosure | unallowlisted host and missing verifier registrations fail |
| External side-effect plan gating | existing side-effect validation keys on level other than `none` |
| Durable disclosure | migration and dispatch tests cover `external_calls` plus bound hash |

The milestone adds no dependency and retains the Phase 3 durable step allowlist and side-effect
verifiability path unchanged.
