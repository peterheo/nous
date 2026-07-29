# Google Calendar delete tool

- **Verified:** 2026-07-29
- **Directed by:** Peter, following `task_9271cd17`
- **Governance:** `docs/project/DECISIONS.md`, "The Calendar bridge gets a
  delete tool (2026-07-29)". Supersedes the "delete absence" property recorded
  in `GCAL_BRIDGE.md`.

## Why

The remediation section of
`build_history/phase4/verification/UNCOMMANDED_SIDE_EFFECT_AND_CLOCK_REPAIR.md`
records that the operator removed the uncommanded event by hand, because the
bridge exposed `list/get/create/update` and nothing else. The harness could
make an external mutation it could not retract.

No stop line was in the way. Phase 5 §9 forbids model-initiated server and
policy change, wildcard host entries, and payment or account-creation servers;
Phase 7 §9 governs ingestion. Neither constrains the tool surface of a server
the operator has already ratified.

## What was built

`servers/gcal_bridge.py` — `tool_delete_event(event_id)` issues
`DELETE /calendar/v3/calendars/primary/events/{id}?sendUpdates=none`, the same
fixed-path, attendee-free shape as the existing writes, and returns
`{"event": {"event_id": …, "status": "cancelled"}}`. Registered in `TOOLS` with
`destructiveHint: true` — an annotation the harness treats as a third-party
claim (Phase 5 §6) and which grants the tool nothing.

`servers/http_bridge.py` — `read_no_content`, splitting the shared
`_perform` (redirect refusal, size bound, fixed error reasons) out of
`read_json`. `read_json` keeps its exact behavior for every existing caller.

`servers/gcal_bridge.py` request plumbing — `_api_call` holds the
one-401-refresh-retry loop; `_api_request` is the JSON path and `_api_no_content`
the 204 path. The retry is shared rather than duplicated for the delete.

## Two failure shapes, deliberately distinguished

| Upstream | Meaning | Result |
| --- | --- | --- |
| 204 | deleted now | success |
| 410 | existed, already cancelled | success, `idempotent_replay: true` |
| 404 | no such event | `BridgeError: event_not_found` |

410 keeps a retry after an ambiguous failure safe. 404 must not be a success:
the `event_id` was wrong, and reporting a deletion that did not happen is the
same false-report failure that made `task_9271cd17` a defect record rather than
a planning note.

## Harness posture — unchanged, and checked rather than assumed

- `harness/mcp/manager.py` registers every discovered MCP tool with
  `side_effect_level="external"`; `confirmation_policy` defaults to `"always"`
  and `receipt_class` to `"transactional"`, which sets `max_retries=0`. No
  policy row is needed, and none was added.
- `memory_distillation` is `None`: `delete_event` is not in the
  `{create_event, get_event, update_event}` tag in `manager.py`, nor in
  `_CALENDAR_TOOLS` in `harness/memory/artifacts.py`. A deletion therefore
  records `artifact_distillation_skipped` with reason `unsupported_tool`. The
  CLAUDE.md hard rule that the allowlist stays closed is satisfied by not
  widening it.
- A `verifiable` receipt class would be wrong here and was not configured:
  `get_event` on a deleted event answers 404/410, so the verify call cannot
  observe the effect it is meant to confirm. The delete's own status is the
  evidence.

## Verification

`tests/contract/test_provider_bridges.py`, three tests (the directory had no
Calendar coverage at all — the original `tests/servers/test_gcal_bridge.py` was
removed in the guidance-first suite rebuild, commit `97a25b0`):

- the request the bridge builds — method, pinned-calendar path, `sendUpdates=none`,
  bearer header, and no refresh token anywhere in it;
- a 204 with no body is a deletion receipt, not a parse error;
- 410 is idempotent success and 404 is `event_not_found`.

The 204 case was confirmed red before the change: routing the delete through
`read_json` raises `BridgeError: upstream_invalid_json` on a deletion that
succeeded.

Full offline suite 465 passed, 6 live ceremonies deselected. `ruff check .` and
`ruff format --check .` clean.

## Not verified here

No live call was made. The tool reaches the operator's real calendar only after
a rebuild and reconnect, at which point discovery registers it; a live
commissioning entry belongs in `LIVE_GCAL_ATTACH.md`. Not yet deployed.

## Accepted consequence

Deleting an event does not retract the artifact memory distilled from its
creation. Phase 8 forbids automatic memory deletion for any lifecycle reason,
so the harness must not do this on its own; the operator uses
`python -m harness.cli.memory delete`.
