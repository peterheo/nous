# Voice I/O live verification

**Status: PENDING — no physical-phone round-trip has been recorded.**

**Opened:** 2026-08-08
**Normative gate:** `BUILD_SPEC_MOBILE.md` §5.4, §6.5, §9

Record only sanitized status, timestamps, latency, content types, byte counts,
and opaque turn ids. Never paste audio, transcripts, assistant text, tokens,
request bodies, engine bodies, or raw logs here.

## Immutable inputs

- Harness revision: `PENDING`
- Mobile revision: `PENDING`
- iPhone / iOS version: `PENDING`
- STT/TTS units and models: `parakeet-stt.service` — whisper.cpp 1.9.2
  `parakeet-cli`, Parakeet-TDT-0.6B-v3 Q8; `kokoro-tts.service` —
  kokoro-onnx 0.4.7, Kokoro v1.0, `af_heart` (2026-08-17 rollout;
  physical listening still pending)
- Start/end timestamps with timezone: `PENDING`

## Preconditions

- [x] `parakeet-stt.service` and `kokoro-tts.service` are active and
      loopback-only (2026-08-17 host/proxy verification).
- [ ] The exact harness and app revisions are deployed to the tailnet and phone.
- [ ] `[voice].enabled = true`; companion auth is required and operator and
      companion credentials remain distinct.
- [ ] The app was locally signed and installed; microphone access is granted
      only after the explicit hold action.

## Round-trip

- [ ] Hold for a spoken request of about 10 seconds, release, and record STT
      latency plus returned duration/character count only.
- [ ] Correct at least one character and prove no turn exists before Send.
- [ ] Tap Send, record the opaque turn id, and verify the text entered the
      ordinary chat path.
- [ ] Tap `Listen` on that assistant response and record TTS latency, WAV
      content type, and byte count only. Verify another response does not
      autoplay and that Stop ends playback.
- [ ] On a reply of several sentences, record time from tap to **first audio**
      and confirm it reflects the first sentence rather than the whole reply
      (offline measurement against the deployed engine: 7.55 s unchunked,
      2.49 s chunked, for 429 characters).
- [ ] Listen through the whole of that reply: every sentence is spoken, in
      order, once, and the joins between chunks are acceptable to the ear. This
      is the judgement no offline test can make.
- [ ] Press Stop mid-reply, on a chunk boundary if it can be caught: playback
      ends and the *rest of the reply* does not begin. No failure banner
      appears — a cancelled request is not a tailnet failure.
- [ ] Ask for a reply that will contain emphasis, a list, and a code span. On
      screen: emphasis is drawn and its markers absent; the list, code, and any
      link markers are still visible; the user's own turn is verbatim. Aloud:
      no "asterisk", "underscore", or "backtick", and no word missing.

## Boundaries and failures

- [ ] A deliberately over-cap clip is rejected rather than truncated.
- [ ] Disable voice and relaunch: both controls disappear after the 409 probe.
- [ ] Stop Parakeet and then Kokoro in turn; each failure is visible, sends
      nothing automatically, and leaves no audio file behind.
- [ ] Background during capture: capture cancels, no transcription occurs, and
      restoring the app sends nothing.
- [ ] Speak confirmation-like text while an action is parked: it remains an
      editable chat draft and no confirmation request occurs.
- [ ] Inspect app cache after success, failure, cancellation, stopped playback,
      and app backgrounding; no capture or synthesized WAV remains.
- [ ] Inspect durable events/logs/database using a unique non-secret marker:
      metadata events exist, but no raw audio or unsent transcript text exists.

## Offline gates for the exact deployed revisions

| Gate | Result | Timestamp / concise output |
| --- | --- | --- |
| App tests / types / lint / format | PENDING | rerun for deployed commit |
| Harness tests / Ruff | PENDING | rerun for deployed commit |
| Local iOS signed build | PENDING | physical device required |

## Result

**PENDING**
