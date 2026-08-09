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
- Whisper and Piper unit revisions/models: `PENDING`
- Start/end timestamps with timezone: `PENDING`

## Preconditions

- [ ] `whisper-stt.service` and `piper-tts.service` are active and loopback-only.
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

## Boundaries and failures

- [ ] A deliberately over-cap clip is rejected rather than truncated.
- [ ] Disable voice and relaunch: both controls disappear after the 409 probe.
- [ ] Stop Whisper and then Piper in turn; each failure is visible, sends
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
