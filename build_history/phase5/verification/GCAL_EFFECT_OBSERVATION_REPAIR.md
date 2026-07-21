# Google Calendar Effect Observation Repair Verification

- **Verified:** 2026-07-20
- **MCP gateway:** `pytest -q tests/m20/test_mcp_gateway.py` → 9 passed
- **Calendar bridge:** `pytest -q tests/servers/test_gcal_bridge.py` → 11 passed
- **Focused external/MCP/Calendar set:** 37 passed
- **Full suite:** 434 passed, 2 deselected
- **Ruff lint/format:** 143 files clean
- **Live deployment:** rebuilt/restarted `nous`; reapplied the always-confirmed verifiable
  `create_event → get_event(event_id)` policy; `mcp test gcal` rediscovered 4 tools and returned the
  new event-ID guidance
- **Live receipt diagnosis:** three failed creates carried invalid separator-bearing event IDs and
  `invalid_argument:event_id`; the bridge rejected them before any Google request
- **Verdict:** valid writes reconcile through the exact provider ID and text success; rejected writes retain their actionable error

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Calendar lookup uses created ID | regression confirms `event_id=0123456789abcdef` is passed to the lookup tool |
| Text lookup is observed | regression confirms successful MCP text content resolves as `completed` |
| Failed writes keep their error | regression confirms `invalid_argument:event_id` is retained and no lookup runs |
| Model sees the ID contract | bridge catalog regression requires hexadecimal/base32hex and no-separator guidance |
| Invalid IDs stop before approval | registry regression accepts a hexadecimal ID, rejects a separator-bearing ID, and proves arbitrary regex is still stripped |
| Existing behavior remains | prior regression confirms a tool without a matching action field receives its internal idempotency key |
| Bridge behavior remains sound | all bridge handshake, credential, read, create/update, retry, redaction, fail-closed, and production-client tests pass |
