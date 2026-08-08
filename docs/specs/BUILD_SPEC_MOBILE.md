# BUILD_SPEC_MOBILE — Nous Mobile Companion v1 (iOS, React Native + Expo)

Drafted 2026-07-19 at operator direction (platform decisions: iOS
first; React Native + Expo managed workflow). This file becomes
normative for mobile-interface scope on its `DECISIONS.md`
ratification entry, which starts MB1. Rationale lives in
`DESIGN_MOBILE_APP.md`; voice rationale in `DESIGN_VOICE_IO.md`.

This spec amends **zero stop lines** (§0.2). It governs two codebases:
additive harness deltas in this repository (MB1–MB2) and the new
`nous-mobile` repository (MB3–MB5). Where it and any prior spec seem
to differ, the prior spec wins — a conflict means this spec is being
misread, because it was designed to need no amendment.

Requirement keywords as in `BUILD_SPEC.md`: MUST / MUST NOT binding;
SHOULD deviations need a written note (`DECISIONS.md` for harness
work, the app repo's `DECISIONS.md` for app work).

---

## 0. Entry Gate and Ground Rules

**Entry gate (MUST).** MB1 MUST NOT begin until the `DECISIONS.md`
ratification entry exists. MB3 MUST NOT begin until MB1–MB2 are green
(the app is never developed against an unscoped API). Voice was
ratified 2026-08-08 and its contract is §5.4; MB5's voice milestone
items activate once those endpoints are built. Until they are, MB5
completes without them and the voice UI remains feature-flagged off.

**Ground rules.**

- The harness dependency allowlist is unchanged; MB1–MB2 add zero
  packages.
- The app repo carries the house discipline in miniature: a pinned
  lockfile, the §2 dependency allowlist, its own `DECISIONS.md` for
  deviations, and tests colocated with source.
- The app is a shell. It holds no model, no memory, no tools, no
  credentials beyond its own companion token, and no logic that
  decides anything the harness could decide.
- Nothing in this spec creates a new origination path: app task
  creation is the existing operator/API path of v6 §3's closed
  threefold rule.

### 0.1 What survives unchanged (MUST)

- Model proposes, infrastructure decides; disclosures render only
  from durable dispatch records, never model text.
- Confirmation binding (`tool_id`, `arguments_hash`, disclosure) and
  its server-side re-verification on every confirm, from any client.
- The management surfaces' property of rejecting tool-execution
  context, and their operator-only reachability (now enforced by
  scope as well as locality).
- All transaction contracts; the secrets detector at every sink; the
  offline-test rule (the default harness suite gains no mobile,
  network, or Expo dependency of any kind).

### 0.2 Stop-line amendments (exhaustive)

None. Every stop line of every ratified spec remains in force.

---

## 1. What Is Being Built

**Harness (this repo):**

1. Always-on bearer enforcement and a two-scope token model
   (`operator`, `companion`) with deny-by-default route classing.
2. `GET /sessions` — session discovery for multi-device resume.

Explicitly deferred, not built here: SSE streaming for `/chat`
(v1.1, its own design note — it touches the §5.1 turn-commit
contract's visibility edge).

**App (`nous-mobile` repo):** an iOS app — chat (typed; voice when
available), session list, task list/detail/cancel, and the
parked-action confirmation queue with biometric-gated confirm.

---

## 2. Pinned Stack

**Harness:** no additions.

**App (allowlist — additions require an app-repo `DECISIONS.md`
entry):**

- Expo SDK (managed workflow), React Native, TypeScript (strict).
- `expo-router` (navigation), `expo-secure-store` (token),
  `expo-local-authentication` (Face ID / Touch ID),
  `expo-av` (record/playback; voice milestone only).
- HTTP via built-in `fetch`; state via React alone (no state
  library); styling via React Native primitives (no UI kit in v1).
- Dev/test: `jest-expo`, `@testing-library/react-native`, the Expo
  toolchain, ESLint + Prettier.

**Builds are local:** `npx expo run:ios` / Xcode to the operator's
own device with a personal signing profile. EAS cloud builds are NOT
used in v1 (the bundle contains no secrets, but the house posture is
that nothing leaves the machines without a recorded reason — and
there is none). App Store distribution is out of scope (§9).

---

## 3. Repository Layouts

**Harness additions:**

```text
harness/api/app.py        # scope dependencies, route classing, /sessions
harness/config.py         # [server] require_bearer, companion_token_env
tests/mb1/                # scope matrix, startup validation
tests/mb2/                # /sessions contract
```

**`nous-mobile` (new repository):**

```text
app/                      # expo-router routes
  (chat)/index.tsx        #   chat + session switcher
  tasks/                  #   list, [taskId] detail
  confirmations/          #   parked-action queue
  inbox/                  #   stub (Phase 11)
  settings.tsx            #   origin display, lock settings, sign-out
src/
  api/                    # typed client: one origin, one token, all
                          #   endpoint signatures in one module
  auth/                   # provisioning (QR), SecureStore, app lock,
                          #   biometric re-auth gate
  audio/                  # push-to-talk recorder, WAV 16 kHz mono
                          #   conversion, playback (voice milestone)
  components/
DECISIONS.md              # app-side deviations and dependency adds
README.md                 # build, provisioning, and ceremony notes
```

---

## 4. Configuration

**Harness `config.toml`:**

```toml
[server]
host = "127.0.0.1"
port = 8321
bearer_token_env = "HARNESS_TOKEN"
require_bearer = "auto"            # "auto" (today's semantics) | "always"
companion_token_env = ""           # e.g. "HARNESS_COMPANION_TOKEN";
                                   # non-empty REQUIRES require_bearer="always"
```

Startup validation (MUST): a non-empty `companion_token_env` with
`require_bearer != "always"` fails startup with an explicit message;
`require_bearer = "always"` with no operator token set fails startup.
Fail-closed, at process start, not first request.

Voice (§5.4), disabled by default:

```toml
[voice]
enabled = false                    # false = both /voice/* routes 409
stt_base_url = "http://peter-sys:8892"   # whisper.cpp server
tts_base_url = "http://peter-sys:8893"   # Piper HTTP wrapper
max_audio_seconds = 120
max_audio_bytes = 8000000
max_tts_chars = 4000
timeout_s = 60
```

**App configuration:** exactly one origin (the tailnet HTTPS name)
and one companion token, both provisioned per §6.3; the origin is
stored as ordinary preferences, the token only in SecureStore.

---

## 5. API Contract

### 5.1 Scope classes (normative table)

Two token classes. `operator` reaches everything. `companion`
reaches exactly the following; every route not listed — including
every future route — is operator-only until a spec amendment or
recorded decision classes it otherwise:

| Route | Companion |
|---|---|
| `GET /health` | yes |
| `POST /chat` | yes |
| `GET /sessions` | yes |
| `POST /task`, `POST /task-session` | yes |
| `GET /task/{id}`, `GET /tasks` | yes |
| `POST /task/{id}/confirm`, `/reply`, `/cancel` | yes |
| `POST /voice/transcribe`, `POST /voice/speak` (when built) | yes |
| everything else (`/mcp/*`, `/template*`, `/schedule*`, `/ingest/*`, `/memory*`, `/core-memory*`, future routes) | no |

Out-of-scope requests with a valid companion token return **404**,
byte-indistinguishable from a nonexistent route. Invalid or missing
tokens return 401 everywhere (when `require_bearer = "always"`).
Comparison uses `hmac.compare_digest` for both token classes.

### 5.2 `GET /sessions`

`?limit=` (default 20, max 100). Returns newest-first:
`[{session_id, created_at, updated_at, title}]`, where `title` is
the stored session summary if present, else the first user turn
truncated to 80 chars, else `""`. Read-only, no schema change, all
SQL in `harness/store/`.

### 5.3 Confirmation (existing, restated as the app's contract)

The app renders a parked action exclusively from `GET /task/{id}`
durable fields — the pending action plus its `external_calls` row
(`tool_id`, `provider`, `host` or `local-process`, `data_categories`,
`opt_in_source`) — never from model output. There is no stored
disclosure prose: the app composes the disclosure from those fields,
as the CLI does.

The confirm call carries `action_id` alone, exactly as the CLI does
(`POST /task/{id}/confirm`, body `{"action_id": …}`). The binding is
never client-supplied: the server re-derives `arguments_hash` from
the stored arguments and re-composes the disclosure hash from the
`external_calls` row inside the confirm transaction, and refuses the
confirm if either no longer matches what was parked. The app MUST
NOT send binding fields of its own or gate the confirm on a
client-side binding check — that would be a second binding path
beside the server's, and the server's is the only one that decides.

The app MUST NOT cache-and-replay confirmations: a confirm is
composed from a fresh task fetch and sent immediately or not at all
(no offline queue — §9).

### 5.4 Voice endpoints (harness)

Ratified 2026-08-08. Voice is an interface to the existing chat path,
not a capability: STT produces a user turn, TTS renders an assistant
turn, and the router, input secret detector, context assembly, and
confirmation machinery see exactly what they see today. Voice grants
no new authority, no tool, no origination path, and no egress.
Rationale, engine selection, and the rejected alternatives are in
`DESIGN_VOICE_IO.md`, which remains rationale.

Two routes, companion-classed per §5.1, both gated on `[voice]`:

- `POST /voice/transcribe` — audio bytes (WAV, 16 kHz mono; the
  client converts) → `{text, duration_ms}`.
- `POST /voice/speak` — `{text}` → WAV bytes.

Caps come from config and are enforced at the boundary. Oversize
input MUST be **rejected, never truncated** — a silently shortened
clip is a silently altered instruction. With `[voice].enabled =
false` both routes MUST return 409.

**The pipeline is decoupled (MUST).** `/voice/transcribe` is a pure
function: it returns text and does nothing else. The client displays
the transcript for correction and submits it through `POST /chat` as
an ordinary turn. There MUST NOT be a combined transcribe-and-send
endpoint. The review step is the defense against misrecognition
becoming a committed instruction, and the decoupling is what
guarantees voice input is byte-identical to typed input by the time
any harness logic sees it.

**Engines are infrastructure, not tools.** The speech engines join
`llama-gen` and `llama-embed` as external processes with
config-named base URLs. They appear in no registry, are not
dispatched through the gateway, and are not subject to — nor an
amendment of — the `[egress]` allowlist, which governs tool egress.
The offline-test rule of §0.1 extends unchanged: the harness MUST
start and pass the full default suite with neither engine running.

Retention, vocal confirmation, and capture are governed by §9.

---

## 6. Behavioral Contracts

### 6.1 Auth enforcement (harness)

`require_bearer = "always"` enforces the bearer dependency on every
route regardless of bind address — closing the recorded
tailscale-serve bypass (M2 semantics survive only under `"auto"`,
which is the shipped default for unchanged localhost-only deploys).
Scope classing is implemented by extending the existing per-surface
dependency pattern: the app-wide default dependency requires the
operator token; companion-classed routes explicitly swap in the
either-token dependency. Deny-by-default is structural, and the MB1
scope-matrix test enumerates routes from the app object so an
unclassed new route fails CI rather than shipping open.

### 6.2 Sessions UX

Fresh-session-by-default: opening the app starts composing in a new
session; the session list (from `GET /sessions`) is one tap away for
deliberate resume. Cross-device simultaneous writes to one session
are permitted and degrade per the existing optimistic-concurrency
contract (clean failure surfaced as a retry prompt, never silent
loss).

### 6.3 Provisioning and app lock

- Provisioning: an operator CLI subcommand renders a one-time QR of
  `{origin, companion_token}` in the terminal; the app scans it,
  stores the token in SecureStore, and verifies with `GET /health`.
  The CLI never persists the QR content; the token exists in the env
  var and the device enclave, nowhere else.
- App lock: biometric (Face ID) on app open, iOS-standard grace
  period; the app renders a privacy screen in the app switcher.
- **Biometric re-auth immediately before every confirm call** — a
  separate `expo-local-authentication` prompt at tap time, not
  satisfied by the open-time unlock. Decline paths need no re-auth.
- Sign-out wipes SecureStore. Server-side revocation is rotating the
  env var and restarting — MB5's ceremony drills it.

### 6.4 Rendering rules

- Untrusted content (task observations, fetched text) renders as
  plain text with its provenance markers preserved: no linkification,
  no markdown rendering, no auto-loading of any embedded reference,
  in v1.
- Assistant chat text renders as text; any URL is tappable only via
  explicit long-press-and-copy (nothing opens a browser from a tap
  in v1).
- Grant/ledger state (Phase 9, when it exists) never renders — the
  Phase 9 opacity rule includes this client preemptively.

### 6.5 Voice UI (feature-flagged)

Hidden unless `/voice/*` responds (a 409/404 probe at launch sets
the flag). Push-to-talk only; recording stops at release or the
configured max; the transcript arrives in an editable composer and
is sent only by explicit tap (auto-send MUST NOT be built in v1 —
§9, and §5.4 for why the pipeline is decoupled at all). TTS playback
is per-message on demand, never autoplay.

### 6.6 Failure behavior

Tailnet unreachable → an explicit offline banner; every screen
renders last-fetched data clearly marked stale; no action (message,
task, confirm) is queued for later transmission — user actions while
offline fail immediately and visibly. 401 → locked-out state
pointing at re-provisioning. No retry loops beyond one manual
retry affordance.

### 6.7 Privacy posture (app)

No analytics, crash-reporting, telemetry, or advertising SDK of any
kind; no third-party network destination at all — the app speaks to
exactly one origin, ever. Console logging in release builds strips
request/response bodies; the token appears in no log level.

---

## 7. Relation to Ratified and Draft Specs

Phase 4–7 behavior is consumed, not modified. The Phase 8–12 drafts
are untouched; where this spec anticipates them (inbox stub, grant
opacity) it does so read-only and feature-flagged. The voice spec
dependency is one-directional: this app degrades gracefully to
text-only.

---

## 8. Milestones and Acceptance Criteria

### MB1 — Auth hardening and scope classing (harness)
Build: `require_bearer` modes, companion token, scope dependencies,
route classing, startup validation.
Done when: the scope matrix test (auto-enumerated routes × {none,
companion, operator}) passes with every route's expected status and
fails on any unclassed route; startup validation rejects both
invalid combinations; 404-indistinguishability verified byte-wise;
`compare_digest` on both paths; `"auto"` mode is byte-identical to
today for a localhost deploy (golden test); full prior suite green.

### MB2 — Session discovery (harness)
Build: `GET /sessions` per §5.2.
Done when: contract tests cover ordering, limit caps, title
derivation (summary present / absent / empty session); SQL confined
to `harness/store/`; companion scope verified; a two-client
concurrent-turn test reconfirms the optimistic-concurrency failure
mode is clean (no new behavior, pinned by test).

### MB3 — App scaffold, auth, chat (app repo)
Build: repo per §3, provisioning QR flow (CLI subcommand lands in
this milestone on the harness side — thin, over existing config),
SecureStore, app lock, typed API client, chat screen with
fresh-session default and session switcher.
Done when: a local Xcode build on the operator's device provisions
by QR, locks and unlocks biometrically, completes chat round-trips
over tailnet, and lists/resumes sessions; component tests cover the
API client (mocked transport), auth state machine, and composer;
`npx tsc --noEmit` and lint clean.

### MB4 — Tasks and confirmations (app repo)
Build: task list/detail/cancel, confirmation queue per §5.3 with
per-confirm biometric re-auth, decline path, §6.4 rendering rules.
Done when: against a fixture harness, a parked action renders every
disclosure field from the durable record, confirms only after a
fresh fetch + biometric prompt, declines without one; binding
mismatch (server-side re-gate) surfaces correctly; offline behavior
per §6.6 verified with the network disabled mid-flow; untrusted
fixture content renders inert (no links, no markdown execution).

### MB5 — Voice UI (conditional), hardening, live ceremony
Build: §6.5 if voice endpoints exist; privacy screen; release-build
log stripping; `LIVE_MOBILE_V1.md` under
`build_history/interfaces/mobile/`.
Done when the ceremony records, from the physical phone over
tailnet: scope probes (management routes 404 under companion token,
all routes 401 tokenless), chat/session/task round-trips, one real
parked action confirmed with biometric and one declined, the
revocation drill (token rotated server-side → app locked out →
re-provisioned), voice round-trip if built, and a final harness
`pytest -q` + `ruff check .` green alongside the app's own test
suite.

Definition of done for v1: MB1–MB5 green, zero harness dependency
additions, the app dependency list exactly §2, and the ceremony
file recorded.

---

## 9. Stop Lines — MUST NOT Build

- The operator token on the device, in any form, ever; no companion
  reach into management surfaces; no scope additions outside a
  recorded amendment to §5.1's table.
- Public exposure of any kind: no Tailscale funnel, no port
  forwarding, no cloud relay, no push-notification SDK (APNs/FCM
  content push remains declined; content-free nudges ride the
  existing reminder relay only).
- Client-side queuing or replay of confirmations; auto-send of voice
  transcripts; autoplay TTS.
- **Persisting raw audio, anywhere.** Not in the database, not on
  disk, not in events, not in logs, on success or failure. Request
  bodies are processed in memory and discarded. Events carry metadata
  only: `voice_transcribed {duration_ms, chars}`, `voice_synthesized
  {chars}`, `voice_engine_error {which, status}`. Transcripts persist
  exactly as much as typed text does — as turns, when and only when
  the client sends them. TTS output is ephemeral response bytes.
- **Any code path that treats recognized speech as a confirmation
  input.** Confirmation stays an authenticated tap bound to the
  action with the disclosure displayed (§5.3, §6.3). A transcript
  containing "yes, send it" is conversational text like any other. A
  misheard word must never be able to fire an external action.
- **A wake word, or any always-on capture.** Capture is
  client-initiated per utterance, push-to-talk only, and the server's
  duration cap bounds every clip regardless of client behavior. Out
  entirely, not deferred.
- **Cloud speech APIs of any kind**, for either direction. Voice
  audio is biometric personal data; both engines run on the
  operator's machines and transport is localhost/tailnet.
- Analytics, crash-reporting, or any third-party network
  destination; EAS cloud builds; App Store distribution in v1.
- On-device model, memory store, tool execution, or decision logic
  duplicating the harness; the app never interprets content, only
  renders it.
- SSE/streaming in v1 (deferred to its own design note); WebSockets;
  any second transport.
- Harness dependency additions; app dependency additions outside §2
  without an app-repo `DECISIONS.md` entry.

If any of these seems necessary to pass a milestone, the milestone
is being misread — re-read §5 and §6 before writing code.
