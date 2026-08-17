# Sandbox probe in the deployed image (2026-08-16)

`BUILD_SPEC_PHASE13.md` §0 entry gate item 3 — *the sandbox is demonstrated,
not assumed, in a container matching the deployed one*. The M49 probe ran in a
throwaway `python:3.12-slim`; this one runs the actual `nous-harness:latest`
image with the deployed container's network mode and mounts.

The running `nous` container was **not** touched: this is a separate
`docker run --rm` from the same image.

## Container under test

Matched against `docker inspect nous`:

| | Deployed `nous` | Probe |
|---|---|---|
| image | `nous-harness:latest` | same |
| network | `host` | `--network host` |
| `/secrets` | `/root/nous-secrets:ro` | same |
| `security_opt` | **none** | `seccomp`, `apparmor`, `systempaths` unconfined |
| `cap_add` | none | none |

The `security_opt` row is the deployment change §6.4.2 requires and the one
still owed on the live container. `cap_add` stays empty — probed at M49 and
confirmed unnecessary.

Neither `bwrap` nor `git` is in the image today; the probe installs both, and
the Dockerfile change makes that permanent.

## Results

| # | Property | Result |
|---|---|---|
| 1 | sandbox starts under the three relaxations | `SANDBOX_OK` |
| 2 | no network by any route | TCP-by-IP `BLOCKED`, TCP:443 `BLOCKED`, DNS `BLOCKED (gaierror)`, 1 interface visible |
| 3 | `/secrets` unreachable | `SECRETS_HIDDEN` |
| 4 | project bind writable | `WRITE_OK` |
| 5 | protected subtree read-only *inside* the sandbox | `PROTECTED_RO` |
| 6 | nothing else writable | `ESCAPE_WRITE_BLOCKED`, `DATA_UNREACHABLE`, `SOURCE_HIDDEN` |
| 7 | runaway command bounded by the deadline | killed at 5 s, host alive |
| 8 | leftover sandbox processes | 0 |
| 9 | `git` available for §6.5 snapshots | 2.47.3 |

Row 2 is the one that matters most and is the reason `--unshare-all` is
load-bearing rather than defensive: the container shares the host's network
namespace — the tailnet, the LAN, the llama servers — and the sandbox sees a
single loopback interface. `tools/egress.py` does not and cannot constrain a
subprocess, so this is the whole of the containment.

Row 3 is not a vacuous pass: the probe first asserts the *container* can see
`/secrets` (it can), then that the sandbox cannot.

Row 5 confirms the mechanism §6.4 needs for the protected set: a `--ro-bind`
of a subtree layered over a writable `--bind` of its parent wins. So a command
cannot write what a file tool is refused, and can still read it.

## What this does not prove

- The live `nous` container still runs without the three `security_opt`
  entries, so `run_command` would fail closed there today. Applying them is a
  redeploy and an operator act.
- Output capping, secret redaction of stdout, and the truncation flag are
  harness behaviour rather than sandbox behaviour, and are proven by
  `tests/security/test_code_sandbox.py` rather than here.
- A fork bomb specifically was not run; row 7 used a busy loop. `--unshare-pid`
  contains the process tree and the deadline kills the group, but the pid-limit
  behaviour under a real fork bomb is worth one more probe before the live
  ceremony.

## Reproducing

`scripts/` holds no probe; it was run ad hoc as:

```sh
docker run --rm --network host \
  -v /root/nous-secrets:/secrets:ro -v <probe-dir>:/probe:ro \
  --security-opt seccomp=unconfined \
  --security-opt apparmor=unconfined \
  --security-opt systempaths=unconfined \
  --entrypoint sh nous-harness:latest /probe/sandbox_probe.sh
```
