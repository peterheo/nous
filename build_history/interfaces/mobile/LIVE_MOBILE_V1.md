# Mobile v1 live ceremony

**Status: PENDING — physical-phone ceremony has not run.**

**Opened:** 2026-08-08
**Normative gate:** `docs/specs/BUILD_SPEC_MOBILE.md` MB5

This file is both the runbook and the eventual evidence record. Unchecked
items are not passes. Never paste an operator token, companion token, pairing
payload, request/response body, or private task content here; record only
status, timestamps, opaque record ids, and sanitized observations.

## Immutable inputs

- Harness revision for offline gates: base `5808ed6` plus the uncommitted MB5
  working tree (replace with the ceremony commit)
- App revision for offline gates: base `276da83` plus the uncommitted MB5
  working tree (replace with the ceremony commit)
- iPhone model / iOS version: `PENDING`
- Xcode version / signing profile kind: `PENDING`
- Tailnet HTTPS origin (hostname may be recorded, no credentials): `PENDING`
- Start/end timestamps with timezone: `PENDING`

## Preconditions

- [ ] A local `npx expo run:ios --device` / Xcode build is installed on the
      operator's physical phone with a personal signing profile. No EAS build.
- [ ] Tailscale is connected on the phone; `tailscale serve` is tailnet-only;
      Funnel and public forwarding are absent.
- [ ] Harness `[server].require_bearer = "always"`; operator and companion
      tokens are distinct and populated from their configured environment
      variables.
- [ ] The working trees and deployed revision are recorded; unrelated dirty
      state is explained.
- [ ] A safe real action that requires confirmation and a second action that
      may remain parked are prepared. Their payloads are not copied here.

## 1. Device build and privacy hardening

- [ ] Pair from the printed provisioning payload; verify the token is never
      shown again by the app and the first content screen still requires
      biometric unlock.
- [ ] Open a conversation and a parked-action disclosure, background the app
      from each, and inspect the iOS switcher. Record that only the opaque
      `Nous / Locked` cover appears, with no flash of underlying content.
- [ ] Return within and beyond the one-minute grace period. Record that the
      privacy cover is independent of whether another biometric prompt is due
      and that an unsent draft survives.
- [ ] Exercise chat, task detail, one failed request, and one server refusal in
      a release build while collecting device console output. Record the
      sanitized search proving no request body, response body, origin, or token
      appears. Do not attach raw logs if they contain private data.

Evidence / timestamps: `PENDING`

## 2. Authentication and scope from the phone

Use a device-originated probe that does not persist either credential outside
SecureStore. Compare status, content type, and body bytes; record hashes or
sanitized summaries, not tokens.

- [ ] Every mounted API route returns 401 with no Authorization header. Attach
      the route inventory/count used by the current-tree scope-matrix test.
- [ ] Representative management surfaces under the companion credential — at
      minimum memory, MCP servers, schedules/templates, ingest, and grants —
      each return Starlette's generic 404, byte-identical to a nonexistent
      route.
- [ ] `GET /health`, `POST /chat`, `GET /sessions`, task list/detail, confirm,
      reply/cancel classing are reachable with the companion credential (the
      ceremony does not have to mutate through every route).
- [ ] No app or device path ever receives or uses the operator token.

Evidence / timestamps: `PENDING`

## 3. Required interface flows

- [ ] Start a fresh chat, receive an answer, list sessions, deliberately resume
      that session, and receive another answer. Record session/turn ids only.
- [ ] List tasks and open task detail over tailnet.
- [ ] Confirm one real parked action: fresh detail fetch → Face ID prompt →
      confirm call. Record task/action/receipt ids and verify the durable action
      completed; record no action arguments or observation bodies.
- [ ] Decline a second parked action by leaving without authenticating or
      sending a confirm. Re-fetch and record that it remains parked and no
      external action ran.
- [ ] Disable network mid-chat and mid-confirm. Each action fails immediately
      and visibly; restoring network sends nothing until a new explicit tap.
- [ ] Render the MB4 hostile fixture content on-device. URLs stay inert,
      markdown syntax stays literal, and no external reference auto-loads.

Evidence / timestamps: `PENDING`

## 4. Revocation drill

Amended by MB6 (2026-08-09): the credential is compiled into the build, so
revocation ends in a rebuild rather than a re-provisioning.

- [ ] Rotate only the server-side companion token and restart the harness
      (`docker compose up -d nous` — editing `.env` alone does nothing).
- [ ] The next app call receives 401 and the app enters the `revoked` state,
      naming the rebuild as the only recovery. Biometric unlock cannot
      recover it, and no screen offers to accept a credential.
- [ ] Rebuild with the new `NOUS_COMPANION_TOKEN`, unlock, and repeat
      `GET /health` plus one chat or session request successfully.
- [ ] Confirm the old token remains rejected and the operator token was never
      placed on the phone.

Evidence / timestamps: `PENDING`

## 4a. MB6 additions

- [ ] Build with `NOUS_COMPANION_TOKEN` unset and verify the app renders the
      §4 refusal and issues no request at all (packet capture or server log
      showing zero calls from the device).
- [ ] Enter a conversation session, complete at least three exchanges
      hands-free, and verify each sent transcript appears verbatim as the user
      turn.
- [ ] Verify the five phases are distinguishable on screen, and that ending is
      one tap in each of: mid-capture, mid-request, mid-playback.
- [ ] Background the app mid-capture and verify the session ends, the clip is
      discarded, and it does not resume itself on return.
- [ ] Say nothing for the patience window and verify the session ends rather
      than holding the microphone open.
- [ ] With a task parked, speak confirmation-like words inside a conversation
      session and verify no confirmation call occurs and the task stays parked.
- [ ] Verify light and dark both render every screen legibly.

Evidence / timestamps: `PENDING`

## 5. Conditional voice disposition

Current implementation disposition: **implemented offline; device evidence
pending.** The harness working tree now mounts and companion-classes both
voice routes, so §6.5 is active and the app includes the voice UI.

- [ ] With voice disabled, launch the app and record that no microphone or
      `Listen` control appears; enable voice, relaunch, and record both controls.
- [ ] Hold to talk, release, correct at least one transcript character, and
      verify no turn exists until the separate Send tap.
- [ ] Background the app while holding to talk and verify capture cancels,
      nothing transcribes, and nothing sends when the app returns.
- [ ] Play one assistant response explicitly, stop another early, and verify
      no assistant response autoplays.
- [ ] Speak confirmation-like words while a task is parked and verify the text
      remains an ordinary chat draft and no confirmation call occurs.
- [ ] Inspect the app container after success, engine refusal, cancellation,
      and playback; no capture or synthesized WAV remains in cache.
- [ ] Complete the separate `build_history/interfaces/voice/LIVE_VOICE_IO.md`
      engine and round-trip gate.

Evidence / timestamps: `PENDING`

## 6. Offline release gates

Run once against the exact commits installed/deployed for the ceremony.

| Gate | Result | Timestamp / concise output |
| --- | --- | --- |
| App `npm test` | PASS | 2026-08-09 (MB6); 94 passed / 15 suites |
| App `npm run typecheck` | PASS | 2026-08-09 (MB6); no diagnostics |
| App `npm run lint` | PASS | 2026-08-09 (MB6); no diagnostics |
| App `npm run format` | PASS | 2026-08-09 (MB6); all files matched |
| Local iOS release bundle/build | PARTIAL | 2026-08-08T23:47-04:00; telemetry-disabled `expo export --platform ios` passed, 1,161 modules / 2.5 MB Hermes; Xcode/device build pending |
| Harness `.venv/bin/pytest -q` | PASS | 2026-08-09 (MB6); 646 passed, 6 live deselected |
| Harness `.venv/bin/ruff check .` | PASS | 2026-08-09 (MB6); all checks passed |
| Harness `.venv/bin/ruff format --check .` | PASS | 2026-08-09 (MB6); 213 files formatted |
| App dependency list exactly allowed §2 set | PASS | 2026-08-09 (MB6); `expo-file-system`, `@expo/vector-icons`, `expo-haptics`, and the `expo-av`→`expo-audio` replacement each carry the required app decision. `expo-status-bar` is no longer unused — MB6's theme-aware root layout imports it — so the removal question it was blocked on is closed. `expo-secure-store` was removed |
| Harness dependency diff: zero additions | PASS | 2026-08-09 (MB6); no requirements or `pyproject.toml` delta |

## Final disposition

- [ ] Every item above is complete or has a spec-authorized not-applicable
      disposition with evidence.
- [ ] Defects found during the ceremony have regression tests and recorded
      repairs; the entire ceremony was rerun after the last repair.
- [ ] MB5 and mobile v1 are declared green in `PROGRESS.md`, `CLAUDE.md`, and
      the mobile app README only now.

Result: **PENDING**
