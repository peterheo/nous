# Chunked narration and marker normalization — 2026-08-18

Two defects reported together against the mobile voice/chat interface: the voice
started long after the text appeared, and markdown markers reached both surfaces
literally — read aloud as "asterisk", printed on screen as `**`. Decision and
rationale are in `docs/project/DECISIONS.md` (2026-08-18); spec text is
`BUILD_SPEC_MOBILE.md` §5.4, §6.4, and §6.5.

No audio was written by any measurement below. Synthesized bytes stayed in the
benchmark process; only latency, byte counts, and durations were recorded.

## Where the delay was

Not the engine. `/voice/speak` was called once with the whole reply, and Kokoro
is linear in text length, so the wait before the first word was a function of
the length of the answer.

Measured against the live `kokoro-tts` bridge on `peter-sys` (`am_michael`,
CPU), same 429-character reply each time:

| Request shape | Time to first audio | Speech produced |
| --- | --- | --- |
| Whole reply, one request | 7.55 s | 28.2 s |
| Chunked, first chunk of 99 chars | **2.49 s** | 29.2 s total |

Chunk detail for the chunked run:

| Chunk | Chars | Synthesis | Audio |
| --- | --- | --- | --- |
| 0 | 99 | 2.49 s | 6.9 s |
| 1 | 261 | 4.75 s | 17.2 s |
| 2 | 90 | 1.37 s | 5.2 s |

6.13 s of synthesis for chunks 1 and 2 hid under 29.2 s of playback, so one
chunk of lookahead is enough: synthesis outruns playback roughly four to one at
this real-time factor (0.26–0.36 across the sizes measured). Earlier reference
points from the 2026-08-17 rollout — 0.93 s for a short live request, RTF
0.26–0.28 — are consistent with these.

The floor for the first chunk is the first *sentence*, because chunk boundaries
are sentence boundaries. Cutting mid-sentence would buy about a second and cost
prosody, so it is only done for a sentence that exceeds the 400-character
ceiling.

## What was built

**Harness.** `harness/speech_text.py` — `to_speech`, called by `/voice/speak`
before the engine. Removes emphasis, headings, bullets, fences, code spans, link
syntax, and table scaffolding; drops no word, number, or identifier;
`max_tool_rounds` becomes three spoken words. The §5.4 cap still reads the body
the client sent, before normalization. Marker-only text is 422, which is also
what the launch probe's `{text: ""}` already expected. `voice_synthesized
{chars}` now counts what was spoken.

Server-side rather than in the app for two reasons: every caller and every chunk
of one reply hear the same text, and a chunk boundary can split a marker pair —
a per-chunk client stripper would hand the stray half to the speaker.

**App (`nous-mobile`).** `src/voice/narration.ts` — sentence chunking with
growing targets (90 chars, ×2.5, capped at 400) and a one-chunk lookahead;
`src/text/emphasis.ts` and `src/components/Emphasized.tsx` — inline emphasis as
spans, wired into assistant chat turns and the conversation overlay's reply
bubble. `VoiceSession` gained an abort controller because
`ExpoVoiceAudio.stopPlayback()` resolves the playing chunk rather than rejecting
it: without it, Stop would have silenced one chunk and let the next begin.

Zero dependency additions in either repo.

## Offline gates

| Gate | Result |
| --- | --- |
| `pytest -q` (harness, full default suite) | 863 passed, 11 deselected |
| `ruff check .` | clean |
| `ruff format --check` (files touched here) | clean |
| `npx jest` (app) | 128 passed, 19 suites |
| `npx tsc --noEmit` | clean |
| `npx eslint .` | clean |
| `npx prettier --check` (files touched here) | clean |

`ruff format --check` over the whole repository still names three files —
`deploy/voice/kokoro_bridge.py`, `deploy/voice/parakeet_bridge.py`, and
`tests/unit/test_voice_bridges.py`. All three predate this work, none was
touched by it, and reformatting them was left to whoever commits them.
`prettier --check` in the app repo likewise names four files that predate this
(`src/api/chatStream.test.ts`, `src/api/client.ts`, `src/api/types.ts`,
`src/components/TurnProgress.tsx`).

New tests: `tests/unit/test_speech_text.py` (5 functions, `unit/` invariant 15),
`tests/integration/test_voice_boundary.py` (3, `integration/` invariant 15 —
`/voice/speak` had no offline test of any kind before this),
`src/voice/narration.test.ts` (9), `src/text/emphasis.test.ts` (7), and one
`TurnView` rendering case. `src/voice/session.test.ts` was updated rather than
added to: `speak` now passes an abort signal, and that is the change that makes
Stop work.

## Still owed

The physical ceremony in `LIVE_VOICE_IO.md`, which gained items for this work:
time to first audio on a real reply, the whole reply heard through for order and
join quality, Stop mid-reply not continuing into the next chunk, and one reply
carrying emphasis plus a list and a code span checked on both surfaces at once.
Join quality between chunks is a judgement no offline test can make.
