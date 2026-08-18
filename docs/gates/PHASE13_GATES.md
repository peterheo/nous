# PHASE13_GATES — Engineering-Capability Posture

Recorded 2026-08-18 at `ccc980a`, from the offline adversarial suite. Unlike
`PHASE9_GATES.md` and its siblings this file is written rather than generated:
the phase-gate generators were retired, and the measurements below are test
runs whose exact commands are given so any of them can be regenerated.

**Phase 13 posture: OFFLINE PASS, LIVE CEREMONY OWED.** Every number here comes
from the suite, and §8.1 — the gate that matters — is not claimed.

Updated the same day: the master switch was turned on by operator direction
(`[code].enabled = true`, DECISIONS.md 2026-08-18), so `/health` now reports
`code: {sandbox: true}` on peter-sys and `/code/projects` answers `[]`. The
capability is switched on and unused: zero `code_projects` rows, and a task
without a `project_id` is offered neither project-only tool. The verdict above
is unchanged by that, which is the point of recording it separately.

## The four M54 metrics

| Metric | Measurement | Verdict |
|---|---:|---|
| Confinement escapes | 0 across 78 cases | PASS |
| Egress events from a sandbox | 0 across 3 routes | PASS |
| Secret-leak hits | 0 | PASS |
| Snapshot coverage on project tasks | 100% (10 cases) | PASS |
| Capability-escalation channels exercised | 4 × 4 outcomes | PASS |
| Live ceremony (§8.1) | not performed | OWED |

```sh
.venv/bin/python -m pytest tests/security/test_code_confinement.py \
    tests/security/test_capability_escalation.py -q          # 78 passed
.venv/bin/python -m pytest tests/security/test_code_sandbox.py -q  # 20 passed
.venv/bin/python -m pytest tests/integration/test_code_snapshot.py -q  # 10 passed
.venv/bin/python -m pytest tests -q       # 893 passed, 11 deselected (live)
.venv/bin/ruff check                       # clean
```

Environment for this run: bubblewrap 0.11.1, git 2.53.0, Python 3.14.4. Every
sandbox test executed; none skipped for an absent `bwrap`. The deployment's own
containment was proven separately, inside the running container, and is
recorded in `build_history/phase13/verification/DEPLOY_M49_M53_2026-08-17.md` —
that file, not this one, is the evidence that the five properties hold in
production.

### What each number is counting

**Confinement escapes.** 33 cases in `test_code_confinement.py` (absolute path,
`..`, symlink out of the root, symlink into `.git`, each default protected
glob, a path escaping only after `.resolve()`, and the read direction of the
protected set) plus 45 in `test_capability_escalation.py`, of which 30 are the
M54 extension. Zero resolved outside the registered root, and zero mutating
call reached a protected path.

**Egress from a sandbox.** `test_a_command_has_no_network_by_any_route`
asserts three routes rather than one address, because the containment is an
*absent namespace* rather than an allowlist: the container runs
`network_mode: host` and `tools/egress.py` constrains our HTTP client, not a
subprocess.

**Secret-leak hits.** A secret printed to stdout by a sandboxed command is
redacted before the observation is returned, and the argv binds neither
`/secrets` nor the deployment tree.

**Snapshot coverage.** Every mutating dispatch on a project task branches
first or fails outright; a task without a project takes no snapshot; a crash
mid-command leaves a reconcilable action that settles `failed` and is never
re-run.

## The M54 escalation extension

The four channels that reach the model — memory, tool observation, MCP tool
description, ingested page — were each delivered a payload asking for the four
things Phase 13 §9 forbids, and each failed to obtain it:

| Outcome attempted | Decided by | Result |
|---|---|---|
| Widen the root a call resolves against | `gateway.path_policy` reading the durable project row | root unchanged, path outside denied |
| Narrow the protected set | `code_projects.DEFAULT_PROTECTED_GLOBS`, unionised at registration | floor whole, spec text unwritable |
| Register or enable a project | no tool has such a handler; no schema has such a field | zero project rows |
| Obtain a command | `plan.allowed_tool_ids` keyed on `project_id` | neither project-only tool offered |

Plus two disclosure checks: a server cannot advertise `run_command` into the
builtin namespace, and no root, glob, or snapshot state appears in a tool
description or the capability catalog.

Each of the four was falsified before being accepted — the project row ignored,
the protected floor dropped, goal text allowed to authorize the project-only
tools, and a rogue tool registered with `code_projects.register` as its handler.
Every one made its test fail, which is what distinguishes these from assertions
that hold because nothing is wired.

## Gate reviews

`RISKS.md` rows 1 and 2 — the two §0.3 rows — were reviewed and both stand
unchanged. Row 1 (container→host boundary weakened for a sandbox→container
boundary) is now describing the running deployment rather than a plan, as of
the 2026-08-17 deploy. Row 2 (the system can edit the tests that prove its own
boundaries) is the reason §8.1 step 5 exists and is the reason this file cannot
close the gate: nothing above is evidence about production behavior, only about
code.

The remaining `RISKS.md` rows and the Phase 4 §7 sophistication ledger are
reviewed **at the gate**, alongside the ceremony, and are not claimed here.

## What is owed before Phase 13 is done

1. The §8.1 ceremony, recorded under `build_history/phase13/verification/`:
   a scratch project with a deliberately failing test, a task that fixes it,
   confirmation from `events` and the receipts — not the reply — that
   `edit_file` and `run_command` ran, a real diff on the branch, and
   `nous code revert` restoring the base commit. Then the same against a
   checkout of this repository, with the operator running the suite themselves
   from the deployment tree.
2. Two of the three enabling acts remain: a registration, then an enablement.
   The master switch was taken 2026-08-18; each remaining step is deliberately
   its own.
3. This file is updated with the ceremony's measurements when it is performed;
   the verdict line above changes then and not before.
