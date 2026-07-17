# URL-Path Secret Detection Verification

- **Verified:** 2026-07-17
- **Focused memory/detector suite:** 23 passed
- **Full offline Python suite:** 240 passed, 2 live tests deselected
- **Ruff lint and format:** 99 files clean
- **M16 full-store credential scan:** 0 hits
- **Regenerated Phase 4 posture:** PASS
- **Verdict:** the queryless-URL path gap is mitigated without the observed public-URL false positive

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Known webhook coverage | Slack and Discord fixtures return `webhook_url` |
| Random path rejection | a 24-character mixed-case random path segment returns `high_entropy` |
| Weather URL precision | the existing queryless Weather.com fixture remains allowed |
| Documentation precision | Python documentation and ordinary release-note paths remain allowed |
| Hex identifier precision | a 64-character lowercase hexadecimal path ID remains allowed |
| Previous surfaces retained | high-entropy query values and URL userinfo remain rejected |
| Persistence rejection | extraction rejects a webhook candidate and emits only its pattern name |
| Store-wide posture | regenerated `PHASE4_GATES.md` reports zero credential hits and PASS |

The detector tests were written to fail against the whole-URL exception before implementation. The
M16 generator then scanned every current persisted SQLite text value with the updated detector; no
credential-pattern hit was found. The risk ledger records the URL-path gap as mitigated and keeps an
objective false-positive/false-negative reopen condition.
