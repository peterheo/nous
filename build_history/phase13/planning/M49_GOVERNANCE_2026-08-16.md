# M49 — Phase 13 governance record (2026-08-16)

Governance only; no code. This memo records what was decided, what was probed
before deciding, and what was knowingly accepted — so a future reader does not
have to reconstruct any of it from the spec alone.

## The decision

The operator directed that Nous be given coding capabilities. Three shapes were
put, each with its stop-line cost stated *before* the choice:

| Option | Stop lines crossed | Consequence |
|---|---|---|
| Edits only, no execution | none | Ships in days; the edit→test→fix loop never closes, so code arrives with no evidence it works |
| Operator-registered command catalog | one (Phase 4 §9, narrowed as Phase 5 already narrowed it once) | Model picks a command id, never a command string; direct precedent |
| **General shell + write access to this repository** | **three** | Chosen |

The operator chose the third, and chose a checkout of this repository over the
workspace alone. This is an owner-authority decision, not a
`BUILD_SPEC_PHASE4.md` §7 metric-triggered activation; §7 is untouched and this
phase sets no precedent that it may be bypassed.

## Entry gate disposition

| Gate item | Evidence | Disposition |
|---|---|---|
| Prior suite green, `ruff` clean, `RISKS.md` reviewed | Owed at M50 entry, not at M49 — this milestone writes no code. | Deferred to M50. |
| M49 governance record complete | This memo, `BUILD_SPEC_PHASE13.md`, the `DECISIONS.md` entry of 2026-08-16, two `RISKS.md` rows, and the `CLAUDE.md` authority-order / phase-posture / Traps amendments. | Satisfied. |
| Sandbox demonstrated, not assumed | Probed 2026-08-16, before the spec was written. Matrix below. | Satisfied. |

The gate is open by operator direction. Unlike Phases 9, 11, and 12, no item
was waived against missing evidence: the one item that could be measured before
code was measured.

## The sandbox probe

Run in `python:3.12-slim` — the deployment base image — with `--network host`,
matching the nous service. `bwrap` failed three times, each with a distinct
message requiring a distinct flag. Stopping at any one of them reads as "the
sandbox is impossible in this container", which is why the full sequence is
recorded:

| Attempt | Result |
|---|---|
| defaults | `bwrap: No permissions to create new namespace` |
| `+ seccomp=unconfined` | `bwrap: Failed to make / slave: Permission denied` |
| `+ apparmor=unconfined` | `bwrap: Can't mount proc on /newroot/proc: Operation not permitted` |
| `+ systempaths=unconfined` | **works** |
| `+ cap_add: SYS_ADMIN` | no change — probed and **not** required |

`--cap-add SYS_ADMIN` alone, and `apparmor=unconfined` alone, both fail at the
first message: the three relaxations are jointly necessary and individually
insufficient.

Two further findings only a probe produces:

- **`--unshare-all` is load-bearing beyond the network.** It implies
  `--unshare-user`, and without that bwrap cannot create *any* namespace
  unprivileged. Probed directly: `--unshare-net` alone, `--unshare-net
  --unshare-pid`, and `--unshare-net --unshare-ipc --unshare-uts` all fail with
  `Creating new namespace failed: Operation not permitted`.
- **The base image has merged `/usr`.** `--ro-bind /bin /bin` shadows the
  symlink and `/bin/sh` disappears — surfacing as
  `execvp /bin/sh: No such file or directory`, which reads as a permissions
  fault and is not one. The fix is `--symlink usr/bin /bin` and the same for
  `lib`, `lib64`, `sbin`.

With the working configuration, all four §6.4.1 properties hold:

| Property | Probe result |
|---|---|
| No network, despite `network_mode: host` | `NET_BLOCKED` |
| `/secrets`, bind-mounted `:ro` into the container | `SECRETS_HIDDEN` |
| The project bind is writable | `WRITE_OK` |
| Nothing outside the bind is writable | `ESCAPE_WRITE_BLOCKED` |

Both `--proc /proc` (fresh procfs) and `--ro-bind /proc /proc` work once
`systempaths=unconfined` is set; the spec pins the fresh mount, which is the
stronger of the two.

## What was accepted rather than mitigated

Both are `RISKS.md` rows and `BUILD_SPEC_PHASE13.md` §0.3.

1. **The container→host boundary is weakened to buy a sandbox→container
   boundary.** Favourable for the threat this phase introduces — the harness
   process already holds full container authority, runs as root, shares the
   host network namespace, and has `/secrets` mounted, so the container
   boundary never constrained a model-authored command. Worse for a different
   threat: a compromise of the harness process itself now has a shorter path to
   the host. Declined mitigation, recorded for revisit: a separate sandbox
   container holding the relaxations, which needs the Docker socket
   (root-equivalent on the host, strictly worse) or a privileged sidecar with
   its own API and audit surface.
2. **The system can edit the tests that prove its own boundaries.** `tests/` is
   deliberately outside the protected set, because fixing a failing suite is
   the archetypal task and protecting it would make the capability useless. No
   code mitigation is proposed. The procedural one is binding and is written
   into §8.1: a suite run reported by a Nous task is not evidence; the
   operator's own run, from the deployment tree, against the merge, is.

## What was declined

- Any network inside the sandbox. It would amend the Phase 4 §9 egress bullet
  this phase deliberately leaves standing. `pip install` and `npm ci` are
  operator acts outside the harness.
- A `sandbox = ` config key. A setting that names a weaker containment is the
  fallback §9 forbids; absent containment means absent capability, and
  `run_command` simply does not register.
- A `code_commands` audit table. The action row, receipt envelope, and `events`
  rows already carry it; a second record is a parallel path to keep correct
  forever.
- Retiring the goal word-match that gates `write_file` for non-project tasks.
  It is a guess at intent of the kind `router/rules.py` already removed once,
  but retiring it is a separate decision with its own evidence, not a rider on
  this one.

## Load-bearing design choices, and the invariant each protects

- **Registration is the authorization act** (the Phase 5 pattern). It clears
  the per-edit park through `prepare_write`'s existing `requires_confirmation`
  return — the same shape as a Phase 9 standing grant clearing confirmation on
  an action that already required it, with an operator registration as the
  authority source instead of the trust ledger. It grants nothing else.
- **One confinement site.** `resolve_workspace_path` stays the single resolver;
  only the root it is handed changes, chosen from durable state the model never
  writes. The protected set is checked inside the same function, so "inside the
  root" and "not this subtree" cannot drift apart.
- **The phone cannot reach any of it.** `POST /task` is companion-classed since
  MB7, so `project_id` is operator-token only; `start_task` never sets one, so
  chat cannot reach the code tools either.

## Next

M50 in order: migration 0019, `store/code_projects.py`, root selection and the
protected set in `gateway.py`, `cli/code.py`, and the operator routes — with
`tests/security/test_code_confinement.py` written first.
