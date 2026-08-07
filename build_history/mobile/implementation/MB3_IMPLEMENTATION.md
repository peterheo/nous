# MB3 — App scaffold, auth, chat (2026-08-07)

The first milestone in the second codebase. `nous-mobile` exists at
`/root/nous-mobile`: Expo SDK 57, React Native 0.86, TypeScript strict,
expo-router. MB4 (tasks and confirmations) and MB5 (voice, hardening,
ceremony) are not started.

**What the system can now do.** Hold the companion credential on a device,
unlock it with a face, and have a conversation with the harness over the
tailnet.

**What must never happen.** The credential leaving the enclave; a message
leaving the device without a deliberate tap; anything the harness sends being
treated as more than text.

## Harness side

`harness/cli/provision.py`, console script `nous-provision`:

- `mint` — prints 32 bytes of URL-safe entropy for the operator to export.
  Stores nothing; rotating this variable and restarting is also revocation.
- `show` — prints `{origin, companion_token}`. The origin defaults to
  `https://<[server].host>`: the tailnet HTTPS name that `tailscale serve`
  publishes, deliberately not `host:port`, so the device is never taught a
  route around the proxy.

It writes no file, no event, and no config, because the token is meant to
exist in the server environment and the device enclave and nowhere else — so
there is nothing to clean up afterwards. `show` refuses the three
configurations that cannot safely pair, with the same messages the startup
validation uses.

**Deviation, recorded in `DECISIONS.md`:** §6.3's QR is a printed payload
instead. Rendering one needs an encoder the harness allowlist has no package
for; scanning one needs a camera package §2's exhaustive app allowlist does
not contain. Two dependency amendments to save one paste, and additive later
if wanted.

## App side

```text
app/_layout.tsx     the gate — pairing and lock are not routes, so no deep
                    link reaches past them
app/index.tsx       chat, fresh-session default
app/sessions.tsx    the switcher; resuming is deliberate
app/settings.tsx    origin, connection check, forget this device
src/api/            the one door out
src/auth/           payload parsing, keychain, lock, state machine
src/components/     screens that are not routes, and shared views
```

The pieces worth naming:

- **The state machine is a pure reducer** (`src/auth/state.ts`). Every screen
  asks it what may be shown, so a wrong transition is the difference between
  "locked" and someone else's conversation. Two transitions carry the weight:
  pairing lands in `locked`, never `ready` — possessing the payload is not
  being the person — and a 401 lands in `unpaired` with the credential wiped,
  never `locked`, because offering a Face ID prompt would suggest a face can
  recover a token the server has refused.
- **One client, one door** (`src/api/client.ts`). One origin, one credential,
  no retry, and `Unauthorized` / `Unreachable` / `RequestFailed` kept
  distinct because the app must react to a dead credential, a dead tailnet,
  and an out-of-scope 404 in three different ways. Network errors are
  rethrown opaque: the underlying text carries the URL and headers and holds
  nothing the user can act on.
- **Rendering is inert** (§6.4). Plain `Text`, `dataDetectorType="none"`,
  selectable so a URL can be copied deliberately. No markdown, no
  linkification, nothing auto-loaded.
- **Nothing is queued** (§6.6). A send that fails removes the optimistic turn
  and shows why; the retry is the user's tap.

## Tests

23, colocated, `jest-expo`:

| File | Guarantee |
|---|---|
| `src/api/client.test.ts` (8) | One origin; the credential is attached and never lands in an error; no partition is ever sent; a new session unless one is named; 401 ≠ unreachable ≠ 404; exactly one attempt per call |
| `src/auth/state.test.ts` (6) | Never `ready` without an unlock; a failed unlock holds; a 401 goes to `unpaired`, not `locked`; a late load cannot reopen a signed-out session |
| `src/auth/storage.test.ts` (6) | The pairing payload parses, and a plaintext origin, a missing token, and non-JSON are all refused |
| `src/components/Composer.test.tsx` (3) | Sends only on an explicit tap, never empty, never twice while one send is in flight |

Harness side: `tests/unit/test_provision.py` (4) — the payload names the
proxy origin and never the operator token; the three unpairable
configurations each say why.

`npx tsc --noEmit` clean, `npx eslint .` clean, `npx prettier --check .`
clean, `npx jest` 23 passed. Harness suite 603 passed, `ruff` clean.

## What is not verified

**Everything that needs a device.** There is no Mac in this environment, so
`expo run:ios` has never run: the biometric prompt, the keychain, the
`AppState` re-lock, and the tailnet round-trip are all unexercised outside
mocked transport and a pure reducer. MB3's acceptance criterion — "a local
Xcode build on the operator's device provisions, locks and unlocks
biometrically, completes chat round-trips over tailnet, and lists/resumes
sessions" — is **not met**, and cannot be met from here. It is the operator's
first build.

Also outstanding, by design: the deployed harness still reads
`require_bearer = "auto"` with no companion token, so nothing can pair until
that is changed and the process restarted.

## Known limit

A resumed session shows no earlier turns. `GET /sessions` returns titles, not
transcripts, and §1's harness deltas are exhaustive. The resumed screen says
so rather than implying an empty conversation. A transcript endpoint would be
a third delta and needs a spec amendment.
