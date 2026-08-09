# MB5 — Mobile voice and hardening, with the live gate still open (2026-08-08)

App-repository work lives in `nous-mobile` at `/root/nous-mobile`. This record
separates the implementation from the milestone's physical-phone ceremony:
the app code is built and offline-verifiable, while MB5 and mobile v1
remain **not green** until
`build_history/interfaces/mobile/LIVE_MOBILE_V1.md` contains real device
observations.

## Active scope

`BUILD_SPEC_MOBILE.md` §0 makes voice conditional on the harness endpoints.
The current harness working tree mounts both §5.4 routes, defines `[voice]`,
and companion-classes them, so the voice items are active. MB5 now implements:

- launch-probed push-to-talk with an editable transcript and explicit Send;
- per-assistant, on-demand TTS playback;
- an app-switcher privacy screen;
- release-build log stripping;
- the live-ceremony record and runbook.

## The four boundary questions

1. **What new thing can the system now do?** Record one held utterance into an
   editable chat draft, and play one assistant turn after an explicit tap,
   while retaining MB5's privacy and release-log hardening.
2. **What must never happen?** Voice must never auto-send, autoplay, confirm an
   action, capture after release/background/max duration, retain audio, widen
   the companion scope, or create another network destination.
3. **Which tests prove it?** Client, composer, turn, screen, session, and native
   audio tests cover the launch probe, byte-preserving WAV upload, transcript
   review, duration and inactivity stops, absence from user/confirmation
   turns, explicit TTS, and deletion on success and failure. The privacy and
   release-console tests remain unchanged.
4. **How does it recover halfway through?** Every capture and playback owns one
   ephemeral file and deletes it on success, error, cancellation, replacement,
   backgrounding, and disposal. Failed STT/TTS leaves the draft/action state
   untouched and reports that nothing was sent.

## Implementation

`src/privacy/PrivacyShield.tsx` wraps the entire safe-area/auth/navigation
tree. Every state other than `active` gets an opaque absolute cover above the
still-mounted tree; covered descendants are also hidden from accessibility.
It is deliberately separate from `AuthContext`'s one-minute grace period:
grace controls the next prompt, never whether sensitive pixels are visible.

`src/privacy/logging.ts` replaces `debug`, `error`, `info`, `log`, and `warn`
with no-ops when `__DEV__` is false. This is stronger and less fragile than
trying to redact bodies at each call site. Development logging remains
available, and the API client still turns underlying fetch failures into an
opaque `Unreachable` error without interpolating URL, headers, or bodies.

`src/voice/session.ts` is deliberately incapable of chat or confirmation: it
can start/finish/cancel capture and synthesize/stop playback only. The composer
alone receives its transcript, and the existing Send path remains the only
call to `/chat`. `src/voice/audio.ts` configures iOS for 16 kHz mono linear PCM,
enforces the 120-second client timer through the composer, and deletes Expo
AV's unavoidable cache files through the newly direct `expo-file-system`
dependency. The app decision log records that narrow §2 addition and the
retention interpretation.

## Verification

Voice acceptance tests were red first for the absent feature probe, controls,
session, native-media boundary, duration stop, inactivity cancellation, review
step, and explicit playback. The complete app gates pass: 77 tests / 13
suites, strict TypeScript, ESLint, and Prettier. A telemetry-disabled local iOS
export bundled 1,161 modules into a 2.5 MB Hermes bytecode artifact; this
proves the release bundle, not Xcode signing or a device install. The unchanged
harness passed 646 tests (6 live deselected), Ruff check, and Ruff format.
Exact commands and timestamps are in `LIVE_MOBILE_V1.md`.

The dependency audit found one pre-existing scaffold residue:
`expo-status-bar` is a direct dependency, has no import anywhere in the app,
and is neither named in §2 nor covered by the recorded router-peer exception.
Its removal is awaiting the operator's required remove/repair/augment decision;
the dependency gate stays blocked until then. `expo-file-system` is not residue:
its explicit decision entry exists so raw audio cannot remain in Expo AV's
cache.

Still owed on the physical phone: local Xcode build and signing, switcher
snapshot inspection, release-device console inspection, Face ID and
SecureStore behavior, tailnet scope probes and round-trips, offline mid-flow
behavior, inert rendering on iOS, confirmation and decline, the full token
rotation → lockout → re-provision drill, microphone permission, real WAV
capture/transcription/review/send, TTS playback, and cache cleanup inspection.
