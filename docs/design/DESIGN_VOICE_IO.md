# Design: Voice I/O — Local Speech-to-Text and Text-to-Speech

**Status: ratified 2026-08-08 — rationale only.** The normative text is
`BUILD_SPEC_MOBILE.md` §4 (config), §5.4 (endpoint contract), and §9
(four stop lines); the DECISIONS entry of the same date records the
ratification. This document keeps the reasoning, the engine choices,
and the rejected alternatives, and loses every conflict with that spec.

§2 below argued the M17 pattern was unnecessary because no spec text was
touched. That was accepted as far as it went and then declined: the
argument is sound about *capability* — voice adds none — but §3.4 and
§3.5 are written as MUSTs, and a rationale document cannot carry a MUST.
The four rules that must never be broken now live in §9 where someone
looking for stop lines will find them. Companion document:
`DESIGN_MOBILE_APP.md`, whose app is the only voice client.

## 1. Goal

Talk to nous and hear it answer. Speech becomes a way *in* to the
existing chat path and a way *out* for assistant text — nothing more.
Voice grants no new authority, no new tool, no new origination path,
and no new egress.

## 2. Governing constraints (why zero spec changes)

- **Interface, not capability.** STT produces a user turn; TTS renders
  an assistant turn. The router, secrets detector on inputs, context
  assembly, confirmation machinery — all see exactly what they see
  today. No stop line is approached, so no §0.2-style amendment
  exists to write.
- **Infrastructure providers, not egress.** The speech engines join
  `llama-gen` and `llama-embed` as external processes on peter-sys:
  config-named base URLs, called by the harness the way the LLM and
  embedding servers are called. They are not tools, appear in no
  registry, and are not subject to (or an amendment of) the
  `[egress]` allowlist, which governs tool egress only.
- **Local-first is load-bearing here.** Voice audio is biometric
  personal data. It never leaves the operator's machines: engines run
  on peter-sys, transport is localhost/tailnet, and no cloud speech
  API is involved in any code path.
- **The offline-test rule extends unchanged:** the harness must start
  and pass the entire default suite with neither engine running.

## 3. Proposal

### 3.1 Engines (external, systemd, on peter-sys)

- **STT: `whisper.cpp` server** (`whisper-stt.service`, e.g. port
  8892) — the operational twin of the llama.cpp units: GGML model
  file, CPU/GPU flags, HTTP inference endpoint. Model size (base /
  small / medium) is an operator latency-vs-accuracy choice recorded
  at deploy (§8 Q3).
- **TTS: Piper** (`piper-tts.service`, e.g. port 8893) — fast local
  CPU synthesis. Piper is a CLI, not a server, so `deploy/voice/`
  ships a stdlib-only HTTP wrapper in the `servers/` bridge style
  (single argv-recorded voice model, text in, WAV out, caps enforced)
  plus both unit files. Kokoro is the higher-quality alternative at
  the cost of a Python dependency stack on the host (§8 Q1).

### 3.2 Harness endpoints (thin proxies, zero new dependencies)

Two routes on the existing API, bearer-gated like everything else:

- `POST /voice/transcribe` — audio bytes (WAV, 16 kHz mono; client
  converts) → `{text, duration_ms}`. Hard caps from config on bytes
  and seconds; oversize is rejected, never truncated.
- `POST /voice/speak` — `{text}` → WAV bytes. Text capped at
  `max_tts_chars`; the endpoint synthesizes what it is given and
  stores nothing.

```toml
[voice]
enabled = false            # false = both routes return 409
stt_base_url = "http://peter-sys:8892"
tts_base_url = "http://peter-sys:8893"
max_audio_seconds = 120
max_audio_bytes = 8000000
max_tts_chars = 4000
timeout_s = 60
```

### 3.3 The pipeline is deliberately decoupled

`/voice/transcribe` is a pure function: it returns text to the client
and does nothing else. The client displays the transcript for
correction, then submits it through `POST /chat` as an ordinary turn.
There is no combined transcribe-and-send endpoint in v1 (§8 Q2): the
review step is the cheap defense against misrecognition becoming a
committed instruction, and the decoupling guarantees voice input is
byte-identical to typed input by the time any harness logic sees it.

### 3.4 Retention (MUST)

Raw audio is never persisted: not in the database, not on disk, not
in events, not in logs — request bodies are processed in memory and
discarded, on both success and failure. Events record metadata only:
`voice_transcribed {duration_ms, chars}`, `voice_synthesized {chars}`,
`voice_engine_error {which, status}`. Transcripts persist exactly as
much as typed text does: as turns, when and only when the client
sends them. TTS output is ephemeral response bytes.

### 3.5 Confirmation is never vocal (MUST)

The confirmation of an external action remains an explicit non-voice
act — CLI today, an authenticated tap on the mobile surface tomorrow —
bound to `tool_id` + `arguments_hash` with the disclosure *displayed*.
A transcript containing "yes, send it" is conversational text like any
other; no code path may treat recognized speech as a confirmation
input. A misheard word must never be able to fire an external action.

## 4. Security analysis

- **Speaker identity:** STT cannot authenticate. Anyone speaking near
  an unlocked client is, to nous, the user. Mitigations are
  client-side (push-to-talk only, app/device lock) and §3.5;
  recorded as a RISKS row rather than solved.
- **No always-on capture:** there is no wake-word listener anywhere in
  this design; capture is client-initiated per utterance, and the
  server's duration cap bounds every clip regardless of client
  behavior.
- **Injection surface unchanged:** a transcript is user input on the
  trusted-user path, same as the keyboard; ambient speech from a TV
  is a misuse of the *user* channel, which the review step (§3.3) and
  push-to-talk bound. Untrusted-content rules are untouched.
- **Secrets:** spoken secrets transcribe into text that hits the same
  input detector that guards typed turns. TTS never speaks anything
  the assistant could not already have displayed.

## 5. Alternatives rejected

- **Cloud STT/TTS** (OpenAI, ElevenLabs, platform speech APIs backed
  by cloud): ships voice biometrics off-machine; against the
  project's core posture regardless of quality.
- **On-device platform STT** (iOS dictation) as the canonical path:
  splits accuracy and behavior per client platform; retained only as
  an incidental client fallback — text arriving at `/chat` is text,
  however the client produced it.
- **Combined transcribe-and-send endpoint:** saves one round-trip,
  deletes the correction step, couples voice into the chat path;
  rejected per §3.3.
- **Wake word:** an always-on microphone is a standing capture
  surface with no governance story worth its convenience; out
  entirely, not deferred.

## 6. Acceptance tests and verification

Offline, tests first: both routes against `httpx.MockTransport`
fakes; 409 when disabled; byte/second/char caps enforced at the
boundary; engine timeout and error mapping; an M13-style scan proving
no audio bytes or transcript text in the DB, events, or logs after a
transcribe that was never sent; event payloads carry metadata only;
full suite green with no engine configured.

Live (recorded in `build_history/.../LIVE_VOICE_IO.md`): both units
deployed via `deploy/voice/`; a spoken request transcribed, corrected,
sent through `/chat`, answered, and synthesized; latency for a
10-second utterance recorded; one deliberately over-cap clip rejected.

## 7. What this does not touch

No spec text, no stop lines, no tools, no registry entries, no egress
allowlist changes, no new Python dependencies, no schema changes
beyond nothing at all — the database is untouched. Docker image and
compose gain nothing; the engines are host services like the llama
units.

## 8. Open questions for the operator

Q2 and Q4 are closed; Q1 and Q3 still block deployment. Numbering is
preserved because §3.1, §3.2, and §3.3 cite these by number.

1. **TTS engine:** Piper (proposed: simple, fast, stdlib wrapper) or
   Kokoro (better prosody, heavier host install)?
2. **Transcript review — closed by ratified spec text.** Q4 makes the
   mobile app the only client, and `BUILD_SPEC_MOBILE.md` §9 already
   stop-lines "auto-send of voice transcripts" as normative text. So
   mandatory review is not a preference to be revisited here: the only
   surface that could relax it is forbidden to, and reopening the
   question means amending that spec rather than answering this one.
3. **Whisper model size:** start `small` (proposed) and revisit with
   measured error rate?
4. **CLI voice mode — resolved 2026-08-08: no.** The operator directed
   that speech-to-text and text-to-speech be built on the mobile
   interface only. The CLI stays keyboard-first and gains no audio
   path; `DESIGN_MOBILE_APP.md` §3.3 carries the same decision from
   the client side. This resolves the question as proposed and changes
   no text above — the §3.2 endpoints were always client-agnostic.
