# Design: Mobile Companion App (React Native)

**Status: rationale for `BUILD_SPEC_MOBILE.md`.** On 2026-07-19 the
operator directed the detailed build spec and resolved the platform
questions: **iOS first, React Native + Expo managed workflow**; the
gap solutions of §7 (auth-first sequencing, fresh-session default,
streaming deferred to v1.1) were reviewed and accepted. The build spec
carries the normative text once its ratification entry lands in
`DECISIONS.md`; this document remains rationale. Companion draft:
`DESIGN_VOICE_IO.md` (this app is its only client). v6 §3 already
names "tailnet clients" as an anticipated user surface; this document
designs the first one.

## 1. Goal

Nous in the operator's pocket: chat (typed and spoken), task status,
and — the part that changes daily usefulness most — **confirming
parked actions from the phone**. Today a Phase 6 scheduled task that
parks waits until Peter is at a terminal; a mobile confirmation
surface is what makes parking livable *before* Phase 9 grants exist,
and the approval surface for grant-worthy evidence after.

## 2. The precondition that must land first (security)

Per the recorded M2 decision, the bearer check applies only when the
configured host is not 127.0.0.1 — and `tailscale serve` proxies
tailnet traffic *to* the localhost bind. Exposing the API over
tailnet today would therefore serve an **unauthenticated operator
API to every device on the tailnet.** Before any exposure:

- `[server]` gains `require_bearer_always = true` semantics (or
  equivalent): bearer enforced on every route regardless of bind
  address, with the existing fail-closed startup check extended.
- Verified by test and by a live probe from a second tailnet device
  before the app ever connects.

This is a harness change with its own tests, sequenced first, and it
is worth doing even if the app never ships.

## 3. Architecture

### 3.1 Connectivity

Tailscale on the phone; harness API published via `tailscale serve`
as tailnet-only HTTPS (the reminder provider's existing pattern — no
new trust fabric, no public exposure, no cloud relay, no CORS
surface). The app speaks to exactly one origin: the tailnet name.

### 3.2 Scoped tokens (server-side design meat)

The single operator bearer today reaches everything, including
management surfaces. The phone must not carry that. `[server]` gains a
second credential class:

- **`companion` scope** — allowed: `/chat`, sessions, `/tasks`
  (list/create/cancel/status), the confirmation endpoints,
  `/voice/*`, and the Phase 11 inbox when it exists.
  Denied (404, indistinguishable from absent): `/mcp/servers*`,
  schedules/templates admin, ingest sources, grants (Phase 9), memory
  administration — every governance surface stays reachable only with
  the operator token from localhost.
- Route classing is server-side and deny-by-default: a route is
  companion-reachable only by explicit allowlist; new routes land
  operator-only until classed.
- The companion token lives in the device secure enclave
  (Keychain/Keystore), is provisioned by QR from the operator CLI
  (§8 Q4), and is revocable server-side without touching the operator
  token.

Creating a task from the phone is the existing "operator/API"
origination path — the closed threefold origination rule of v6 §3 is
untouched.

### 3.3 The app

`nous-mobile/` — a separate repository. The harness dependency
allowlist governs the Python package and is not amended; the app has
its own pinned lockfile and carries the house discipline (minimal
dependencies, each recorded in its README). React Native +
TypeScript; Expo managed workflow proposed for audio recording,
secure storage, and build tooling (§8 Q1).

v1 screens, deliberately few:

1. **Chat** — sessions, typed input, push-to-talk voice: record →
   `/voice/transcribe` → editable transcript → send (the mandatory
   review step from the voice design); optional TTS playback of
   replies via `/voice/speak`. **This app is the only voice client**
   (operator decision, 2026-08-08): the CLI stays keyboard-first and
   `harness/cli/chat.py` gains no audio path. Microphone capture and
   playback therefore exist on exactly one surface, which is also why
   the mandatory review step has exactly one implementation to get
   right. The §3.2 endpoints stay client-agnostic HTTP regardless —
   the app is their only caller, not their interface.
2. **Tasks** — list with status, detail view with plan/receipt
   summaries rendered from durable records; cancel.
3. **Confirmations** — the parked-action queue. Each entry renders
   the disclosure *from the durable dispatch record* (never model
   text — the existing §6.4 rule, now with a second UI honoring it),
   shows tool, server/host, and data categories, and confirms with a
   tap that (a) requires device biometric re-auth in-app immediately
   before the call, (b) sends `tool_id` + `arguments_hash` for the
   server's existing binding re-verification. Decline routes the
   task exactly as a CLI decline does.
4. **Inbox** (stub until Phase 11) — pull-only list of originated
   messages once that phase exists.

### 3.4 Notifications — the honest v1 limitation

Content push requires APNs/FCM, which routes payloads through Apple
or Google — declined for content, consistent with everything else in
this project. v1: the app refreshes over tailnet when foregrounded
(poll or SSE), and the existing reminder relay MAY send a
**content-free** nudge ("nous needs attention") through the path
that already exists for reminders. Recorded plainly as a limitation;
revisit only with evidence that nudge-plus-fetch is insufficient.

## 4. Security analysis

- **Stolen / borrowed phone:** companion scope bounds the blast
  radius to chat, tasks, and confirmations — no governance surface.
  Confirmations, the one dangerous power, sit behind in-app biometric
  re-auth. Tailnet device removal + token revocation are two
  independent kill switches. Risk row regardless: a confirmed-attack
  window exists between unlock and revocation.
- **Token handling:** secure enclave only; never in app logs, crash
  reports, or JS bundle; provisioning QR shown once, never persisted
  by the CLI.
- **Server surface growth:** the API becomes reachable by more than
  localhost for the first time. Mitigations: §2 first, tailnet-only
  serve (no funnel), deny-by-default route classing, and the
  existing management-surface property (rejects tool-execution
  context) unchanged.
- **Rendering untrusted content:** task observations shown in the
  app carry the same provenance markers as in the CLI; the app
  renders text, never executes or links it into actions.
- **No on-device intelligence:** the app holds no model, no memory,
  no tools; it is a rendering and capture shell. Everything
  authoritative stays in the harness ("one resident model" and
  durable-state principles untouched).

## 5. Alternatives rejected

- **Tailnet web app / PWA** — genuinely cheaper and worth recording
  as the declined alternative: no app store, no RN toolchain. Falls
  short on the three things that motivate mobile at all: reliable
  microphone capture, secure token storage, and biometric-gated
  confirmation. Declined, not dismissed.
- **Public HTTPS endpoint + auth** — abandons the tailnet trust
  fabric for an internet-facing surface; no.
- **APNs/FCM content push** — content through third-party clouds; no
  for content, acceptable for content-free nudges via the existing
  relay.
- **Full operator parity on mobile** (management surfaces on the
  phone) — maximizes stolen-device blast radius for workflows that
  are rare and deliberate by design; governance stays at the desk.

## 6. Sequencing and verification

Order: §2 auth hardening (harness tests + live tailnet probe) →
`/voice/*` endpoints (voice design) → app v1 against them → live
ceremony recorded in `build_history/.../LIVE_MOBILE_ATTACH.md`:
scope probes from the phone (management routes invisible under the
companion token, 401 without one), chat round-trip, voice round-trip,
and one real parked action confirmed by biometric-gated tap with the
binding verified server-side, one declined.

Server-side changes are all offline-testable: scope classing table,
always-bearer mode, confirmation-endpoint reachability under
companion scope. App testing: component tests in-repo; end-to-end is
the live ceremony (the harness suite gains no mobile dependency).

## 7. Server deltas (exhaustive for v1) — and what this does not touch

The decoupling audit (2026-07-19) confirmed the architecture already
serves this app: the CLI is a thin `httpx` client, and chat, tasks,
confirmation, and memory are all existing API routes. Exactly three
server-side deltas remain:

1. **Auth hardening and scoping** (§2, §3.2): always-enforce bearer
   regardless of bind address; a companion token (env-var pattern,
   like the operator token); route classing built by extending the
   existing per-surface operator dependencies (`require_mcp_operator`
   et al.) — operator-only is the app-wide default, companion routes
   opt in explicitly. Startup validation refuses a configured
   companion token unless always-bearer mode is on.
2. **Session discovery**: a small additive `GET /sessions` (recent
   sessions with timestamps and a derived title — existing summary if
   present, else first user turn truncated). Companion-scoped; no
   schema change. Cross-device concurrency needs nothing new: turn
   commits already carry optimistic concurrency, so simultaneous
   writes to one session fail cleanly rather than corrupt.
3. **Streaming (deferred, v1.1)**: `/chat` stays request/response for
   v1. SSE streaming touches the §5.1 turn-commit contract's edges
   (tokens visible before the turn is durable) and deserves its own
   short design note rather than a rider here.

Does not touch: any spec stop line, the tool registry, origination
rules, memory contracts, the dependency allowlist, or the database
schema (token config-side in v1; a token table only if revocation UX
demands it later, §8 Q3).

## 8. Open questions for the operator

1. **Expo managed vs bare RN?** (Proposed: Expo, accepting its build
   tooling; revisit if its cloud services creep into the path — EAS
   build is convenience, not runtime dependency.)
2. **iOS, Android, or both first?** (Whichever phone you carry —
   answer determines the biometric API and store/sideload path.)
3. **Companion token storage server-side:** config-plus-restart
   (proposed for one device) or a token table with per-device rows
   and audit events (needed the day there are two devices)?
4. **Provisioning UX:** QR from operator CLI (proposed) vs manual
   paste?
5. **Should task *creation* require biometric too**, or only
   confirmations? (Proposed: confirmations only — creation is
   reversible, parked by default, and friction there costs daily
   usefulness.)
