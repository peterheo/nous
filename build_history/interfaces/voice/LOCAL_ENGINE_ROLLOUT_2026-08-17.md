# Local voice engine rollout — 2026-08-17

Operator-directed pilot and rollout on `peter-sys`. Raw request and synthesized
audio were never written by the test or bridge paths: STT used the repository's
existing public JFK fixture and Linux `memfd`; synthesized bytes went to
`/dev/null` or remained in the proxy process. Recorded evidence contains only
latency, byte counts, status, models, hashes, and sanitized fixture results.

## Starting point

- CPU: Intel i7-8700K, 6 cores / 12 threads; RAM: 15 GiB.
- GPU: RTX 3090, 24 GiB; at the baseline snapshot the LLM held 22,870 MiB and
  only 1,254 MiB was free. No speech candidate used CUDA.
- STT: `whisper.cpp` 1.9.2, multilingual `small`, CPU, four threads.
- TTS: Piper 1.6.0, `en_US-lessac-medium`, CPU.
- Both original services were active, enabled, and bound to loopback.

## Controlled benchmark

Identical STT input: bundled 11-second `samples/jfk.wav`.

| Candidate | Result | Latency |
| --- | --- | --- |
| Whisper small, live endpoint | correct | 4.31 s cold; 3.17–3.19 s warm |
| Whisper large-v3-turbo Q5, isolated | correct | 18.44 s; rejected |
| Parakeet Q8 CLI, 4 threads | exact transcript | 1.38 s |
| Parakeet Q8 CLI, 6 threads | exact transcript | 1.04 s |
| Parakeet final HTTP bridge, 6 threads | exact JSON transcript | 1.28 s cold; 1.06–1.07 s warm |

Parakeet peak RSS was about 744 MiB. The bridge starts a fixed CPU-only CLI per
request and serializes requests; its idle RSS after cutover was about 11 MiB.

TTS used the same 120-character sentence for each candidate. Piper measured
0.63 s cold and 0.25–0.31 s warm. Kokoro `af_heart` generated 7.30 s of audio
in 1.87–2.06 s (RTF 0.26–0.28); three voices tested in one process remained
below 840 MiB peak RSS. The final live short-text request took 0.93 s. This
establishes capacity and format, not subjective quality; physical listening is
still owed.

## Installed artifacts

| Artifact | SHA-256 |
| --- | --- |
| Parakeet-TDT-0.6B-v3 Q8 | `4d64e9e96c2792186d072fde0034df0ad670cf680a2f53069052ead827fd600e` |
| Kokoro v1.0 ONNX | `7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5` |
| Kokoro v1.0 voices | `bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d` |

Kokoro is isolated in `/opt/nous-voice/kokoro-venv` with `kokoro-onnx==0.4.7`
and ONNX Runtime 1.29.0. No harness dependency changed.

## Cutover and verification

- Enabled: `parakeet-stt.service`, `kokoro-tts.service`.
- Disabled but retained: `whisper-stt.service`, `piper-tts.service`.
- Both replacements listen on `127.0.0.1` only, ports 8892 and 8893.
- Direct live checks: STT 200 in 1.24 s with the exact fixture transcript; TTS
  200 in 0.93 s with WAV bytes.
- Authenticated Nous checks from the running container: `/voice/transcribe`
  returned 200 with exactly `duration_ms,text`; `/voice/speak` returned 200,
  `audio/wav`, and a RIFF header.
- `deploy/check-nous.sh`: harness `ok`, worker alive, WAL 0 bytes.
- Targeted bridge tests: 3 passed; Ruff clean.

Rollback requires disabling the two new units and enabling the two retained old
units. The phone ceremony in `LIVE_VOICE_IO.md` remains the acceptance gate for
real-speaker accuracy, correction-before-send, listening quality, playback
controls, failure visibility, and retention inspection.
