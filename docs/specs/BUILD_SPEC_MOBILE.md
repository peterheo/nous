# BUILD_SPEC_MOBILE — Nous Mobile Companion v1 (iOS, React Native + Expo)

Drafted 2026-07-19 at operator direction (platform decisions: iOS
first; React Native + Expo managed workflow). This file becomes
normative for mobile-interface scope on its `DECISIONS.md`
ratification entry, which starts MB1. Rationale lives in
`DESIGN_MOBILE_APP.md`; voice rationale in `DESIGN_VOICE_IO.md`.

This spec governs two codebases: additive harness deltas in this
repository (MB1–MB2) and the new `nous-mobile` repository (MB3–MB7).
MB8 (§0.2 item 5) spans both.
It amends stop lines of its own only, and only those §0.2 names
exhaustively; every stop line of every *other* ratified spec remains
untouched. Where it and any prior spec seem to differ, the prior spec
wins — a conflict there means this spec is being misread.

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

No stop line of any *other* spec is amended. Seven of this spec's own
§9 lines are — four at operator direction 2026-08-09, a fifth
2026-08-15, a sixth 2026-08-16, and a seventh 2026-08-18
(`DECISIONS.md`) — and nothing outside this list moves:

1. **Auto-send of voice transcripts** — permitted inside, and only
   inside, an explicitly entered conversation session (§6.5a). Every
   other path to `POST /chat`, including the push-to-talk button,
   still requires an explicit send tap.
2. **Autoplay TTS** — same scope. Outside a conversation session,
   playback remains per-message on demand.
3. **Always-on capture** — narrowed, not lifted. Continuous capture
   is permitted only while a conversation session the human started
   is running in the foreground. **A wake word remains out entirely**,
   which is what the original line was protecting: capture still
   begins with a human act, and the act is now per-session rather
   than per-utterance.
4. **"Content-free nudges ride the existing reminder relay only"** —
   narrowed to the transport, not the payload. The relay MAY carry the
   composed content of a Phase 11 ratified-class message
   (`BUILD_SPEC_PHASE11.md` §0.2, same date). What the line was
   protecting is unchanged and restated: **no push-notification SDK**,
   no APNs or FCM integration, no second transport, and no delivery
   path that is not the one relay. Content on the relay is governed by
   `NTFY_PRIVATE_MODE`; with it false the body reaches a third-party
   server in plaintext, which is an operator election recorded in
   `DECISIONS.md` and reversible by the switch alone.
5. **"SSE/streaming in v1"** — narrowed to a *progress* stream and
   replaced, not lifted, by the four §9 lines that now stand in its
   place (operator direction 2026-08-15, `DECISIONS.md`; design note
   `docs/design/DESIGN_CHAT_PROGRESS_STREAM.md`). `POST /chat` MAY
   answer `text/event-stream` under content negotiation on the same
   route, carrying frames that report the durable status of work the
   turn started. What the original line was protecting is unchanged
   and now stated explicitly: the assistant's reply still reaches a
   client exactly once, in a single terminal frame, only after the
   §5.1 commit has returned — so the biconditional that a reply is
   visible if and only if it is durable survives intact. Token
   streaming of reply text is out entirely rather than deferred.
   No new route, so §5.1's scope table and `COMPANION_ROUTES` are
   unchanged; no second transport; no client-side reconnection.
   Built as **MB8**, spanning both codebases.
6. **"No scope additions outside a recorded amendment to §5.1's
   table"** — honored, not lifted: this *is* that amendment (operator
   direction 2026-08-16, `DECISIONS.md`). §5.1's table gains exactly
   one row, `POST /feedback`, so the device can mark a turn or an
   action wrong at the moment it happens. What the line protects is
   restated and narrowed around the new row: the companion scope gains
   **one write of the human's own words about the assistant's own
   output**, and nothing else. `GET /feedback` and the resolve and
   escalate routes are operator-only and named in the table's
   "everything else" row so the exclusion is written, not inferred —
   escalation records a Phase 9 correction and can suspend a standing
   grant, which is a management surface and stays closed to the
   device. Feedback is inert data: it reaches no model context, no
   memory, and no tool. No new transport, no new credential class, no
   client-side queuing or replay of a failed submission.
7. **"No companion reach into management surfaces"** — narrowed to a
   named set, and this is the recorded amendment the same line
   requires for any §5.1 scope addition (operator direction
   2026-08-18, `DECISIONS.md`). Four surfaces open to the device,
   reads *and* writes: **memory** (including core memory and its
   pending-revision approval), **ingestion** (source registration,
   tool scoping, disable, and the review queue), **grants** (the
   ledger, eligibility, issue, revoke, reinstate), and **lifecycle
   and initiative review** (reports, digests and their resolution,
   the inbox, read marks, mutes). §5.1's table gains exactly the rows
   listed there and no others.

   What the line protects is restated, and now stands on the
   exclusions rather than on the surface count. Three acts stay
   operator-only *inside* opened surfaces, each because it forfeits
   or confers standing authority rather than managing state:
   `POST /grants/corrections` (suspends a live grant and resets its
   evidence window — the act `POST /feedback/{id}/escalate` was held
   back for in item 6), and `POST /initiative/classes` together with
   the class mute, unmute, and retire routes (a ratified class is a
   standing licence to speak unprompted). Whole surfaces stay closed:
   `/mcp/*`, `/code/*` (Phase 13 §6.1 — a device may not decide which
   directories the system can edit), `/schedule*`, `/template*`,
   `POST /session/{id}/partition`, and `GET /feedback` with the two
   fix-list resolution routes. The operator token still never reaches
   the device, there is still one credential class on it, classing is
   still deny-by-default so a route added tomorrow is operator-only,
   and an out-of-scope refusal is still Starlette's own 404.

The **provisioning ceremony** of §6.3 is replaced by build-time
credential injection (§4, §6.3). This amends no stop line: the
device still holds a companion credential and only a companion
credential, and §5.1's table is unchanged. It does move a secret into
the app bundle, which §2 previously noted was empty of them — so §2's
existing prohibitions on EAS cloud builds and App Store distribution
stop being posture and become load-bearing.

**What did not move, and is restated because these are the lines a
conversation loop would otherwise erode:**

- No code path treats recognized speech as a confirmation input.
  Conversation mode reaches `POST /chat` and the two `/voice/*`
  routes and nothing else; confirming stays an authenticated tap with
  the disclosure on screen (§5.3, §6.3).
- No raw audio persists anywhere, on any path, including the loop's.
- No cloud speech API, in either direction.
- The server's per-clip duration cap still bounds every utterance,
  regardless of client behaviour. A session is many bounded clips,
  never one unbounded stream.
- The operator token never reaches the device; companion scope is
  exactly §5.1's table.

---

## 1. What Is Being Built

**Harness (this repo):**

1. Always-on bearer enforcement and a two-scope token model
   (`operator`, `companion`) with deny-by-default route classing.
2. `GET /sessions` — session discovery for multi-device resume.

3. **MB8** — a progress stream on `POST /chat` under content
   negotiation, reporting the durable status of work a turn started.
   Ratified 2026-08-15 (§0.2 item 5); token streaming of reply text
   stays out entirely.

**App (`nous-mobile` repo):** an iOS app — chat (typed; voice when
available), session list, task list/detail/cancel, and the
parked-action confirmation queue with biometric-gated confirm.

---

## 2. Pinned Stack

**Harness:** no additions.

**App (allowlist — additions require an app-repo `DECISIONS.md`
entry):**

- Expo SDK (managed workflow), React Native, TypeScript (strict).
- `expo-router` (navigation), `expo-local-authentication`
  (Face ID / Touch ID), `expo-audio` (record/playback/metering —
  `expo-av`, which this spec originally named, is the legacy module
  and was replaced 2026-08-09), `@expo/vector-icons` (navigation and
  control glyphs, bundled locally — no network fetch),
  `expo-haptics` (control feedback).
- HTTP via built-in `fetch`; state via React alone (no state
  library); styling via React Native primitives and the `Animated`
  API from core (no UI kit, no animation library, in v1).
- Dev/test: `jest-expo`, `@testing-library/react-native`, the Expo
  toolchain, ESLint + Prettier.

`expo-secure-store` left this list when provisioning did (§6.3): with
the credential in the bundle, an enclave copy of the same bytes
protects nothing and only implies a second source of truth.

**Builds are local, and now necessarily so:** `npx expo run:ios` /
Xcode to the operator's own device with a personal signing profile.
The bundle contains the companion token (§4), so EAS cloud builds and
App Store distribution are not posture but hard exclusions — a cloud
build would hand the credential to a third party, which no line of
this spec permits.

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
  auth/                   # build-time credential, app lock, biometric
                          #   re-auth gate
  voice/                  # bounded recorder + metering, WAV 16 kHz
                          #   mono, playback, silence detection, and
                          #   the conversation-session machine (§6.5a)
  components/
  theme/                  # tokens; light and dark, one source
DECISIONS.md              # app-side deviations and dependency adds
README.md                 # build (incl. credential env), ceremony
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
and one companion token, both **injected at build time** and read
from `expo-constants`' `extra` — there is no runtime provisioning
path and no on-device credential store (§6.3). The build reads them
from the environment (`NOUS_ORIGIN`, `NOUS_COMPANION_TOKEN`); they
are never committed, and `nous-provision show` prints the two export
lines for the build shell.

A build with either value missing MUST refuse to talk to anything and
say so on screen (§6.6) rather than start unauthenticated: the app
has exactly one credential, and no credential is not a fallback.
Rotation is a rebuild, and that is the accepted cost of deleting the
ceremony.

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
| `POST /feedback` | yes |
| `/memory*`, `/core-memory*` (all methods, amended 2026-08-18) | yes |
| `/ingest/source*`, `/ingest/review*` (all methods, amended 2026-08-18) | yes |
| `GET /grants`, `GET /grants/eligibility`, `POST /grants`, `POST /grants/{id}/revoke`, `POST /grants/{id}/reinstate` (amended 2026-08-18) | yes |
| `GET /lifecycle/report`, `GET /lifecycle/digests`, `POST /lifecycle/digest/{id}/resolve` (amended 2026-08-18) | yes |
| `GET /initiative`, `GET /initiative/inbox`, `POST /initiative/inbox/{id}/read`, `POST /initiative/mute`, `POST /initiative/unmute` (amended 2026-08-18) | yes |
| `POST /grants/corrections`, `POST /initiative/classes`, `POST /initiative/classes/{id}/mute`, `/unmute`, `/retire` | no |
| everything else (`/mcp/*`, `/code/*`, `/template*`, `/schedule*`, `POST /session/{id}/partition`, `GET /feedback`, `POST /feedback/{id}/resolve`, `POST /feedback/{id}/escalate`, future routes) | no |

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

**`/voice/speak` normalizes formatting markers, and only those
(MUST).** Markdown emphasis, headings, list bullets, code fences and
spans, link syntax, and table scaffolding are removed before the text
reaches the engine, because an engine has no notion of any of it and
reads the markers aloud — `**Yes.**` was spoken as "asterisk asterisk
Yes". No word, number, or identifier may be dropped: a listener hears
what a reader sees with the formatting applied, which is what lets
this sit on the server side of the boundary rather than in a client.
It is not truncation and MUST NOT be confused with the rule above —
the cap is still read against the body the client sent, before
normalization, and text that is *only* markers is refused (422)
rather than sent on as an empty synthesis request. The screen half of
the same defect is §6.4's emphasis rendering; the two MUST agree on
what a marker means.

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

### 6.3 Credentials and app lock

- **No provisioning.** The origin and companion token are compiled
  into the build (§4). There is no pairing screen, no payload to
  transfer, no enclave write, and no state in which the app is
  installed but unpaired. The app verifies the baked credential with
  `GET /health` on first reach, and a failure there is an ordinary
  connectivity or 401 outcome (§6.6), not a provisioning state.
- App lock: biometric (Face ID) on app open, iOS-standard grace
  period; the app renders a privacy screen in the app switcher. The
  lock is now the *only* thing between a found phone and the
  credential, so it is not optional and has no "remember this device"
  escape.
- **Biometric re-auth immediately before every confirm call** — a
  separate `expo-local-authentication` prompt at tap time, not
  satisfied by the open-time unlock, and not satisfied by anything a
  conversation session did. Decline paths need no re-auth.
- Revocation is rotating the env var and restarting the harness; the
  device is then holding a refused credential and MUST say exactly
  that, pointing at a rebuild. There is no sign-out — wiping a store
  that no longer exists would only look like revocation. MB5's
  ceremony drills the rotation.

### 6.4 Rendering rules

- Untrusted content (task observations, fetched text) renders as
  plain text with its provenance markers preserved: no linkification,
  no markdown rendering, no auto-loading of any embedded reference,
  in v1. Unamended, and the amendment below does not reach it.
- Assistant chat text renders as text; any URL is tappable only via
  explicit long-press-and-copy (nothing opens a browser from a tap
  in v1). **Inline emphasis in the assistant's own text is drawn
  rather than printed** (amended 2026-08-18, operator direction,
  `DECISIONS.md`): `**`, `*`, `__`, `_`, and `~~` render as weight,
  slant, and strikethrough, and their markers do not appear on
  screen. The model writes for a reader, and printing its formatting
  as punctuation was a defect in both directions — the same markers
  were being read aloud by the speech engine as "asterisk".
  Deliberately narrow, and the narrowness is what keeps the rest of
  this section standing: emphasis only — no links, headings, lists,
  code blocks, or tables, which all keep their markers; nothing
  rendered becomes interactive, so §9's line on the app never
  interpreting content, only rendering it, holds unchanged; the
  human's own turns are still shown back exactly as typed or
  transcribed; and untrusted content is not touched at all. The
  speech-engine half of the same defect is §5.4's normalization.
- Grant/ledger state (Phase 9, when it exists) never renders — the
  Phase 9 opacity rule includes this client preemptively.

### 6.5 Voice UI (feature-flagged)

Hidden unless `/voice/*` responds (a 409/404 probe at launch sets
the flag). Two modes, and the difference between them is which human
act authorises the send.

**Dictation (unchanged).** Push-to-talk; recording stops at release
or the configured max; the transcript arrives in an editable composer
and is sent only by an explicit tap. This is the only voice path
available outside a conversation session, and §5.4's decoupling is
why it exists at all: a misrecognition is caught by reading it.

**TTS outside a session** stays per-message on demand, never autoplay.

**Playback is chunked, and chunking is playback, not streaming.** A
reply is cut at sentence boundaries and spoken as a pipeline: the
first chunk is small and synthesized alone, each later chunk is
synthesized while the previous one plays. Synthesis is linear in
length, so one request for a whole reply made the wait before the
first word a function of the whole answer (measured 7.55 s for a
429-character reply on the deployed engine; 2.49 s chunked). The
bounds: the reply text arrived once, already committed, before any of
this runs — §9's single-terminal-frame line is untouched, because this
plays text the client already holds. It is repeated calls to the same
`POST /voice/speak`, so there is no second transport and no new route.
Every chunk together says exactly what the reply said, in order, and
Stop cancels the rest of a narration rather than only silencing the
chunk being heard.

### 6.5a Conversation sessions

One tap enters a conversation session; one tap, or backgrounding the
app, leaves it. Inside, the app listens, ends each utterance on
detected silence or the cap, transcribes, sends, plays the reply, and
listens again — hands-free until the human stops it.

The authorising act is entering the session, not each send. That is
the whole of what §0.2 amended, and it is bounded (MUST):

- **Entering is deliberate and visible.** A session starts only on an
  explicit control, never on launch, never on a route change, never
  on a wake word, and never as a remembered preference — the app
  opens in text mode every time.
- **State is legible while it runs.** Listening, capturing,
  transcribing, sending, and speaking are distinguishable on screen
  at a glance. A user who cannot tell whether the microphone is open
  has not been told what the device is doing.
- **Leaving is always one tap, and always available** — including
  mid-capture, mid-request, and mid-playback, where it cancels rather
  than waits.
- **Backgrounding ends the session**, cancelling any capture and
  discarding its bytes. A session never survives into the background,
  and never resumes itself when the app returns.
- **Every utterance is a separate bounded clip** through
  `POST /voice/transcribe`. There is no streaming capture, no
  long-lived socket, and no clip exceeding the server's cap — §9's
  no-second-transport line is untouched.
- **Each turn is displayed as it is committed**: the transcript the
  app sent is shown as the user turn, verbatim, so a misrecognition
  is visible in the transcript even though it was not reviewed before
  sending. This is the compensating control for the lost review step
  and is not optional.
- **An empty or whitespace-only transcript is never sent.** It
  returns to listening.
- **Any failure ends the session** with the reason on screen. Nothing
  is queued, nothing is retried, and the loop never continues over an
  error it did not show (§6.6).
- **A session confirms nothing.** The conversation path reaches
  `POST /chat`, `POST /voice/transcribe`, and `POST /voice/speak`.
  Confirming a parked action is a tap with a biometric prompt on the
  task screen, and speech is conversational text on the way there —
  §9's line on this is unamended and is the reason the loop may be
  built at all.

### 6.6 Failure behavior

Tailnet unreachable → an explicit offline banner; every screen
renders last-fetched data clearly marked stale; no action (message,
task, confirm) is queued for later transmission — user actions while
offline fail immediately and visibly. 401 → locked-out state
pointing at a rebuild with the current token — the credential is in
the binary, so re-entering it is not an option the app can offer.
No retry loops beyond one manual retry affordance.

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

*Superseded in part by MB6: the provisioning half of this milestone
was removed, not repaired. The lock, the client, and the chat
criteria stand.*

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

*Amended by MB6: the revocation drill ends in a rebuild, not a
re-provisioning, and the ceremony additionally records one
conversation session end to end.*

### MB6 — Credential simplification, conversation mode, interface
Build: §4/§6.3 build-time credentials with provisioning and the
device credential store removed; §6.5a conversation sessions; the
§6.4-preserving interface rebuild.
Done when: the app has no code path that reads a credential from
anywhere but the build (proven by a test that the auth machine
has no runtime-entry transition, and by the deleted modules);
a build missing either value renders the §4 refusal instead of
calling anything; the silence detector and the conversation machine
are pure and unit-tested, including empty transcript, cap reached,
failure-ends-session, and backgrounding-cancels-capture; the
conversation client surface is *typed* to `chat`, `transcribe`, and
`speak` so no confirm path exists to test for; §6.4's inert
rendering survives the visual rebuild (no linkification, no markdown,
no data detectors) and is still pinned by test; light and dark both
render; `npx tsc --noEmit`, lint, format, and the app suite green.

Definition of done for v1: MB1–MB6 green, zero harness dependency
additions, the app dependency list exactly §2, and the ceremony
file recorded.

---

## 9. Stop Lines — MUST NOT Build

- The operator token on the device, in any form, ever; no companion
  reach into management surfaces; no scope additions outside a
  recorded amendment to §5.1's table. Removing provisioning changed
  where the companion token lives, never which token it is.
  (Amended 2026-08-16, §0.2 item 6: `POST /feedback`. Amended
  2026-08-18, §0.2 item 7: memory, ingestion, grants, and lifecycle
  and initiative review, reads and writes, minus the
  authority-conferring acts named there. The token clause and the
  recorded-amendment requirement are untouched — the last sentence of
  item 7 is what this line's second clause now means, and the third
  clause is what item 7 satisfies rather than lifts.)
- A second credential source. The build-time value of §4 is the only
  one: no runtime entry field, no on-device store, no "try the last
  known good" fallback, and no unauthenticated mode when it is
  missing.
- Public exposure of any kind: no Tailscale funnel, no port
  forwarding, no cloud relay, no push-notification SDK (APNs/FCM
  content push remains declined; content-free nudges ride the
  existing reminder relay only). (Amended 2026-08-09, §0.2 item 4:
  the relay may carry a Phase 11 ratified-class message's composed
  content. The SDK prohibition, the single-transport rule, and every
  other clause here are untouched.)
- Client-side queuing or replay of confirmations — unamended, and it
  covers the conversation loop like every other path.
- Auto-send of voice transcripts, or TTS autoplay, **anywhere except
  inside a running conversation session** (§6.5a, amended §0.2).
  Dictation still ends in a composer the human taps Send on.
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
- **A wake word — out entirely, not deferred.** No always-on capture
  either: the microphone opens only while a push-to-talk control is
  held, or inside a conversation session the human explicitly entered
  and can leave in one tap (§6.5a). Backgrounding ends capture. The
  server's duration cap bounds every clip regardless of client
  behavior, so a session is a sequence of bounded clips and never a
  stream. Nothing listens for its own cue to start.
- **Cloud speech APIs of any kind**, for either direction. Voice
  audio is biometric personal data; both engines run on the
  operator's machines and transport is localhost/tailnet.
- Analytics, crash-reporting, or any third-party network
  destination. **EAS cloud builds and App Store distribution**, which
  since §4's build-time credential would hand the companion token to
  a third party — the reason hardened, the line unchanged.
- On-device model, memory store, tool execution, or decision logic
  duplicating the harness; the app never interprets content, only
  renders it.
- **Token streaming of assistant reply text.** The reply MUST reach a
  client exactly once, in a single terminal frame, after the §5.1 turn
  commit has returned. No partial, provisional, or pre-commit reply
  text may be sent on any transport. Out entirely, not deferred to a
  milestone.
- **A second transport.** WebSockets, a long-poll channel, a push SDK,
  or any connection that is not the client's own `POST /chat`. The
  progress stream is frames on the response the client is already
  waiting on.
- **Automatic reconnection of a chat stream, on any client.** A dropped
  stream is a failed turn the human re-sends; a client that reconnects
  on its own can commit the turn twice.
- **Progress frames carrying content.** A non-terminal frame may carry
  task and action identifiers, durable status values, plan step text,
  and registry tool ids, and nothing else. Never tool output, never
  retrieved memory, never model reply prose.
- Harness dependency additions; app dependency additions outside §2
  without an app-repo `DECISIONS.md` entry.

If any of these seems necessary to pass a milestone, the milestone
is being misread — re-read §5 and §6 before writing code.
