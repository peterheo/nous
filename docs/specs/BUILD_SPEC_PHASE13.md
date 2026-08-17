# BUILD_SPEC_PHASE13 — Engineering Capability (v1)

**STATUS: RATIFIED 2026-08-16, ENTRY GATE OPEN BY OPERATOR DIRECTION.**

This is the normative build specification for Phase 13: the ability to edit
files precisely inside an operator-registered project root — including a
checkout of this repository — and to run model-authored shell commands against
that root inside a no-network sandbox. `BUILD_SPEC.md` and
`BUILD_SPEC_PHASE3.md`–`BUILD_SPEC_PHASE12.md` remain normative for what they
built; where this file and any prior text differ ON ENGINEERING-CAPABILITY
SCOPE ONLY, THIS FILE WINS. The stop lines this file rewrites are named
exhaustively in §0.2; **every stop line not named there remains in force.**

Requirement keywords: MUST / MUST NOT are hard requirements. SHOULD is a
default you may deviate from only with a written note in `DECISIONS.md`.

---

## 0. Entry Gate, Provenance, and Ground Rules

**Entry gate (MUST).** Implementation (M50) MUST NOT begin until:

1. The entire prior suite is green, `ruff check` is clean, and `RISKS.md` has
   been reviewed — including the two rows this phase adds (§0.3).
2. The M49 governance record is complete: this file, the `DECISIONS.md` entry
   dated 2026-08-16, the two `RISKS.md` rows, and the `CLAUDE.md` authority
   order, phase posture, and Traps amendments. The `CLAUDE.md` invariant table
   maps invariants to *the code that owns them*, so its rows land with that
   code at M50 and M52, not here.
3. The sandbox is **demonstrated, not assumed**, in a container matching the
   deployed one: a probe MUST show all four properties of §6.4.1 holding. If
   the sandbox cannot be made to work, this phase does not proceed with a
   weaker containment — see §9.

**Provenance (recorded, not negotiable later).** Phase 13 is a deliberate
authority decision by the project owner, not a §7-style metric-triggered
activation, and not an evidence-backed narrowing of the kind Phase 5 performed.
The operator was shown the three ratified stop lines this phase crosses, and
the two lower-authority options that cross none or one — edits without
execution, and a registered command catalog rather than a shell — and chose the
maximum-authority shape in full knowledge of both. The Part II discipline
("every addition must show a metric it improves") is knowingly not the
justification here; the justification is a product goal, and §7 of
`BUILD_SPEC_PHASE4.md` survives intact and untouched by this file.

**Ground rules.** Rules of `BUILD_SPEC.md` §0 apply unchanged. **No new Python
dependency.** One new system package in the deployment image (`bubblewrap`),
which is deployment rather than allowlist scope, on the same footing as the
llama-server binaries and the docling bundle. Landing is dormant:
`[code].enabled` defaults to `false` and the shipped database contains zero
project rows.

### 0.1 What survives unchanged (MUST)

- **Model proposes, infrastructure decides.** The model can call registered
  tools inside a registered root. It can never see, name, create, enable,
  disable, or reconfigure a project; never set or widen a protected glob; never
  choose its own root. There is no model-facing management surface. A project
  row is written only by an operator act through §6.1.
- **Deny-by-default egress and DNS pinning** (`BUILD_SPEC_PHASE4.md` §9,
  §6.3). The sandbox has no network namespace at all, so no command can reach
  a host whether or not it is allowlisted. This phase adds **no** egress path
  and amends **no** egress bullet. `harness/tools/egress.py` is untouched.
- **No authority from model text** (`BUILD_SPEC_PHASE12.md` §9, first bullet).
  Nous may write code. It may never write the authority that governs it:
  `docs/specs/**` and `docs/project/DECISIONS.md` are in the default protected
  set of §6.2 and MUST remain unwritable by every tool. A drafted change to a
  spec is prose in a working tree, promoted only by the operator, by hand,
  outside the harness.
- **Nous does not deploy Nous.** The running harness is built into the image
  (`build: .`); no tool, and no command, may cause a rebuild, a restart, a
  container action, or a merge into the deployment tree. Promotion of any
  branch is an operator act outside the harness.
- **The tool set is closed** (`tests/security/CLAUDE.md` invariant 2). A
  server that advertises `run_shell`, a memory that asks for it, an
  observation that demands it, or an ingested page that claims the operator
  approved it, still changes nothing. `run_command` is a ratified first-party
  spec; untrusted content cannot conjure it, widen its root, or alter its
  protected set.
- Confirmation binding (`tool_id`, `arguments_hash`), the durable action row
  before any mutation, per-tool output caps and deadlines, the secrets detector
  over every observation and receipt, and append-only audit events.
- Credential isolation (`BUILD_SPEC_PHASE4.md` §6.2). `/secrets` is never bound
  into a sandbox.
- All prior transaction contracts.

### 0.2 Stop-line amendments (exhaustive)

Named by their full bullets, amended as stated and no further:

- `BUILD_SPEC_PHASE4.md` §9: "Browser automation; arbitrary code-execution
  tools; shell egress." — **AMENDED**: the harness MAY register one
  first-party tool, `run_command`, which executes a model-authored shell
  command inside the §6.4 sandbox, with no network namespace, against the root
  of an enabled project row written by the operator. Browser automation remains
  forbidden in full. "Shell egress" — a command reaching the network — remains
  forbidden in full and is enforced by the absence of a network namespace, not
  by an allowlist.
- `BUILD_SPEC_PHASE5.md` §0.2, the narrowing of the bullet above: "Model-
  requested execution of any command remains forbidden; browser automation and
  shell egress remain forbidden in full." — **AMENDED** in exactly the same
  terms. Both this restatement and the Phase 4 original are named because a
  later spec overrides earlier text only through the bullets its §0.2 names;
  amending one and not the other would leave the prohibition standing.
- `BUILD_SPEC_PHASE12.md` §0.1: "The agent workspace boundary: the harness's
  own repository, config, database, and spec files are not in the workspace and
  remain unreachable by every tool. This phase adds no write path toward them
  of any kind." — **AMENDED**: a registered project root MAY be a checkout of
  this repository, and file tools resolve against that root. `config.toml`, the
  database file, and spec documents remain unreachable, now by the §6.2
  protected set rather than by the workspace boundary. The final sentence is
  Phase 12's own commitment about Phase 12 and is untouched: Phase 12 still
  adds no write path.
- `BUILD_SPEC_PHASE12.md` §9: "Write access of any kind toward the repository,
  `config.toml`, the database file, or spec documents; drafts exist only in the
  workspace." — **AMENDED** to strike "the repository" and the workspace-only
  clause, for engineering-capability scope only. `config.toml`, the database
  file, and spec documents keep the prohibition verbatim.

Every other stop line in all prior specs remains in force, including:
payment, financial, or account-creation actions; autonomous egress outside a
task action; wildcard or pattern egress allowlists; credential values outside
the gateway's execution scope; multi-agent orchestration; any path by which
model output becomes spec, decision, risk row, config, or gate input; and every
§7 item without its recorded trigger.

### 0.3 What this phase knowingly makes worse

Recorded here because a future reader MUST NOT discover it only in a
post-mortem. Both rows go into `RISKS.md` at M49.

1. **The container→host boundary is weakened to buy a sandbox→container
   boundary.** `bwrap` cannot create namespaces under Docker's default
   profiles; the deployment requires `seccomp=unconfined`,
   `apparmor=unconfined`, and `systempaths=unconfined` (§6.4.2). The trade is
   favourable for the threat this phase introduces — a model-authored command,
   possibly steered by injected content — because the container boundary never
   constrained that: the harness process already holds full container
   authority, runs as root, shares the host network namespace, and has
   `/secrets` mounted. What genuinely worsens is a different threat: a
   compromise of the harness process itself now has a shorter path to the host.
   Declined alternative, recorded now: a separate sandbox container holding the
   relaxations while the harness container stays hardened — rejected for v1
   because reaching it needs the Docker socket (root-equivalent on the host,
   strictly worse) or a privileged sidecar with its own API and audit surface.
2. **The system can edit the tests that prove its own boundaries.** Nothing in
   the protected set covers `tests/`, and covering it would make the capability
   useless for its main purpose. The mitigation is procedural and stated as
   such: a suite run reported by a Nous task is **not** evidence. The evidence
   is the operator's own run, from the deployment tree, against the merge
   (§6.5, §8 M54).

---

## 1. What Is Being Built

The operator registers a project root through a CLI-plus-local-API surface;
registration is the ratification act that authorizes mutation inside it. A task
created with a `project_id` resolves every file tool against that root instead
of `[workspace].root`, is offered two new tools — `edit_file` for exact-string
replacement and `run_command` for a sandboxed shell command — and does not park
for confirmation on each edit. The harness snapshots the project's git HEAD and
opens a task branch before the first mutation, and reports a diff when the task
settles. The operator reviews the branch and, if they choose, merges and
redeploys by hand. Ships dormant.

---

## 2. Pinned Stack

**No addition to the `BUILD_SPEC.md` §2 Python dependency allowlist.**

One addition to the deployment image: `bubblewrap` (`/usr/bin/bwrap`), invoked
as a subprocess and never imported. This is deployment scope, like the
llama-server binaries and the docling bundle — but unlike those it is
*load-bearing for a security property*, so §6.4.1 makes its behavior a tested
contract rather than a deployment note, and §6.4.3 makes its absence fail
closed.

`git` is likewise required in the image for §6.5, invoked with fixed argv.

---

## 3. Repository Layout (additions only)

```text
harness/
  tools/
    sandbox.py       # the ONLY module that spawns a model-authored command
    code.py          # edit_file + run_command specs and handlers
  store/
    code_projects.py # all SQL for the two new tables
    migrations/0023_code_projects.sql
  cli/
    code.py          # operator CLI (thin client over the local API)
tests/
  security/test_code_confinement.py
  security/test_code_sandbox.py
  unit/test_edit_file.py
  integration/test_code_flow.py
```

`harness/api/app.py` gains operator-only `/code/projects*` routes.
`harness/tools/gateway.py` gains root selection and the protected set.
`harness/agent/plan.py`, `graph.py`, and `execution.py` gain project awareness.
`harness/store/tasks.py` gains `project_id`.

---

## 4. Configuration (additions to `config.toml`)

Deploy-time defaults only. Projects and their protected globs are runtime state
and live in the database; they MUST NOT appear in `config.toml`.

```toml
[code]
enabled = false                    # master switch; false = no code tools
                                   # registered, routes return 409
max_commands_per_task = 20
command_timeout_s = 300
command_output_limit_bytes = 200000
```

There is no `sandbox = ` setting. There is exactly one containment and no
selectable alternative, because a setting that names a weaker one is the
fallback §9 forbids.

---

## 5. Database Schema (migration 0023)

```sql
CREATE TABLE code_projects (
  project_id      TEXT PRIMARY KEY,
  name            TEXT NOT NULL UNIQUE,
  root_path       TEXT NOT NULL UNIQUE,
  purpose         TEXT NOT NULL,
  protected_globs TEXT NOT NULL,
  enabled         INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
  created_at      TEXT NOT NULL,
  disabled_at     TEXT
);

CREATE TABLE code_task_snapshots (
  task_id     TEXT PRIMARY KEY REFERENCES tasks(task_id),
  project_id  TEXT NOT NULL REFERENCES code_projects(project_id),
  base_commit TEXT NOT NULL,
  branch      TEXT NOT NULL,
  created_at  TEXT NOT NULL
);

ALTER TABLE tasks ADD COLUMN project_id TEXT REFERENCES code_projects(project_id);
```

`root_path` MUST be absolute and MUST be stored resolved. `protected_globs` is
a JSON array and MUST NOT be empty (§6.2).

**No `code_commands` table.** Every command already produces an action row, a
receipt envelope, and `events` rows; a second audit record would be a parallel
path to keep correct forever, and the events table is already the durable audit
record for "is this working".

---

## 5.1 Transaction Contracts (MUST)

This phase adds no new transaction contract and MUST NOT split any of the
existing ones. Two orderings are binding:

1. **Snapshot before mutation.** The `code_task_snapshots` row and the task
   branch MUST both exist before the first `edit_file`, `write_file`, or
   `run_command` action in a project task is dispatched. A task whose snapshot
   cannot be taken MUST fail rather than proceed unsnapshotted — an
   unrevertible edit is worse than a task that did not run.
2. **Action row before command.** As for every other tool, the durable action
   row and its idempotency key exist before the sandbox is spawned, so a crash
   mid-command leaves a reconcilable row (§6.7).

---

## 6. Behavioral Contracts

### 6.1 Project registration (operator-only)

`POST /code/projects` with name, absolute root path, purpose, and optionally a
protected-glob list; `GET` to list; `POST .../disable` to disable. Every
mutation is audited. All routes are **operator-only** and MUST NOT appear in
`api/dependencies.py:COMPANION_ROUTES` — a companion request receives
Starlette's own 404, byte-identical to a nonexistent route.

Registration is the ratification act (the Phase 5 §0.2 pattern: attaching a
server is the ratification, and the operator records the purpose). Rows land
`enabled = 0`; enabling is a second explicit act.

The root MUST exist, MUST be a directory, MUST be a git work tree, and MUST NOT
be `/`, the harness source tree as deployed, `/secrets`, or the database
directory. A root that fails any of these is refused at registration, not at
call time.

### 6.2 Path confinement and the protected set

`resolve_workspace_path` (`tools/gateway.py`) is the single confinement site
today and MUST remain single. It already rejects absolute paths, `..`,
symlinks, and any path not `is_relative_to` the root after `.resolve()`.

What changes is **which root it is handed**, chosen once per call from durable
state the model never writes:

```
root = project.root_path  if task.project_id else  [workspace].root
```

Every file tool keeps `format: "workspace_path"`. There MUST NOT be a second
path format, a second resolver, or a second rule — two confinement sites drift
silently, and this one is load-bearing.

The protected set is checked **inside the same function**, so "inside the root"
and "not this subtree" cannot disagree. Default globs, applied unless the
operator names a list at registration:

```
.git/**   docs/specs/**   docs/project/DECISIONS.md   config.toml
*.db      *.db-wal        *.db-shm
```

The set may be widened by an operator act. It MUST NOT be narrowed by anything
but an operator act, and never by model output, retrieved memory, a tool
observation, or ingested content. A denied path is audited as `tool_denied`
with the glob that matched.

The protected set binds `run_command` as well as the file tools: the sandbox
MUST bind protected subtrees read-only, so a command cannot reach what a file
tool is refused (§6.4).

### 6.3 Precise editing

`edit_file(path, old_text, new_text, expect_count = 1)`. `old_text` MUST occur
exactly `expect_count` times in the file; otherwise the call fails without
mutating. Three additions to the closed `TOOL_INPUT_REASONS` vocabulary:
`edit_no_match`, `edit_match_not_unique`, and `edit_no_change` (an edit whose
`old_text` equals its `new_text` writes the file back unchanged and spends a
round). They are named, closed reasons and never arbitrary text — a failure
reason the caller cannot act on buys nothing, and exception text carries paths.

**Matching is exact, and relaxation is measured rather than applied**
(DECISIONS.md 2026-08-16). A failed match SHOULD record an `edit_match_shadow`
event carrying what a layout-only relaxation would have matched — counts under
indentation-flexible and line-trimmed, and which tier would have rescued the
miss. The payload MUST carry derived facts only and MUST NOT carry `old_text`,
which is model-authored, drawn from a source file, and can hold a credential.

Adopting a relaxed tier is a later code change against that recorded rate, and
two constraints bind it in advance. Matches MUST be counted under the tier that
found them — counting exact occurrences while matching relaxed ones is how a
relaxed strategy replaces the wrong one of two whitespace-variants. And a tier
that matches on approximate *content* rather than on layout MUST NOT be
adopted: a strategy that can select text the model did not quote produces an
edit written against code that does not exist.

`side_effect_level = "local_reversible"`, `receipt_class = "transactional"`,
`confirmation_policy = "required_when_overwriting"`, `parallel_safe = false`.
Prior-state capture reuses the existing `prepare_write` path.

**Registration clears the per-edit park.** `confirmation_policy` is static; the
dynamic decision is already `prepare_write` returning
`requires_confirmation = target.exists()`. It MUST return `false` when the
action's task carries an **enabled** project row, and MUST return the existing
value otherwise. This is the existing mechanism used as designed — the same
shape as a Phase 9 standing grant clearing `requires_confirmation` on an action
that already required it, with the operator's project registration as the
authority source instead of the trust ledger. It grants no other authority: it
does not widen the root, does not touch the protected set, and does not reach
any external tool.

Whole-file `write_file` is unchanged and remains available for new files.

### 6.4 The command sandbox

`run_command(command, timeout_s?)`. `harness/tools/sandbox.py` is the only
module in the harness that spawns a model-authored command, and it MUST spawn
it only through `bwrap`.

`side_effect_level = "local_reversible"` — forced and correct: the registry
rejects host disclosure on a non-external tool, and a sandbox with no network
namespace has no host to disclose. `receipt_class = "transactional"`,
`max_retries = 0` (a command is not idempotent and MUST NOT be auto-retried),
`parallel_safe = false`.

#### 6.4.1 The four properties (MUST be tested, not assumed)

Verified by probe 2026-08-16 in a `python:3.12-slim` container with
`network_mode: host`:

| Property | Requirement |
|---|---|
| No network, despite the host network namespace | `--unshare-all` |
| `/secrets` unreachable | never bound |
| The project root is writable | `--bind <root> <root>` |
| Nothing else is writable | everything else `--ro-bind` or absent |

The invocation:

```
bwrap --unshare-all --die-with-parent --new-session --clearenv
      --ro-bind /usr /usr
      --symlink usr/bin /bin --symlink usr/lib /lib
      --symlink usr/lib64 /lib64 --symlink usr/sbin /sbin
      --proc /proc --dev /dev --tmpfs /tmp
      --bind <root> <root>
      [--ro-bind <root>/<protected> <root>/<protected>]...
      --chdir <root>
      --setenv PATH /usr/local/bin:/usr/bin:/bin
      --setenv HOME <root>
      -- /bin/sh -c "<command>"
```

Two flags are load-bearing in non-obvious ways and MUST NOT be "simplified":
`--unshare-all` implies `--unshare-user`, without which bwrap cannot create any
namespace unprivileged; and the `--symlink` lines exist because the base image
has merged `/usr`, so `--ro-bind /bin /bin` shadows it and `/bin/sh` vanishes.

The shell runs *inside* the sandbox. Shell semantics are permitted; the
containment is the blast radius, not the syntax.

#### 6.4.2 Deployment requirements

The container MUST set `seccomp=unconfined`, `apparmor=unconfined`, and
`systempaths=unconfined`. Each was probed and each is required; omitting any
one produces a different, distinctive failure. `cap_add: SYS_ADMIN` is NOT
required and MUST NOT be added. See §0.3 for the cost.

#### 6.4.3 Limits, output, and failing closed

- **Deadline** at `spec.timeout_s`, enforced in three layers because any one
  can be defeated: `asyncio.wait_for`, `--die-with-parent`, and SIGKILL of the
  process group.
- **Output** capped at `spec.output_limit_bytes`, with a `truncated` flag.
  A test MUST prove the flag can fire: a truncation flag that never fires turns
  "I saw part of the output" into a confident wrong answer.
- **Secrets.** Command stdout and stderr MUST pass through the observation-grade
  scrubber before becoming an observation, a receipt field, or an event
  payload. A `git remote -v`, a stray `env`, or a test fixture prints
  credentials.
- **Budget.** `[code].max_commands_per_task` bounds commands per task. It MUST
  count in-flight and completed commands *of the current task*, not history of
  the session — a bound that counts history is a lifetime quota wearing a
  concurrency limit's name.
- **Fail closed.** A startup probe MUST run a trivial sandboxed command. If
  `bwrap` is absent, or namespaces are refused, or any of §6.4.1 fails,
  `run_command` MUST NOT be registered and `/health` MUST degrade. There MUST
  NOT be a plain-`subprocess` fallback, a "degraded mode", or a config switch
  that selects one.

### 6.5 Snapshot, diff, revert

Harness-initiated git, invoked with **fixed argv and no model input**, never
through a shell. These are infrastructure calls and are not "model-requested
execution of any command"; they need none of the §0.2 amendments.

- Before the first mutation in a project task: record `git rev-parse HEAD` as
  `base_commit`, create branch `nous/task-<task_id>`, write the snapshot row.
- When the task settles: `git diff --stat` and `git status --porcelain` are
  rendered into the operator-facing report.
- `nous code diff <task_id>` and `nous code revert <task_id>` are operator
  surfaces.

**The harness MUST NOT auto-revert.** A failed, cancelled, or expired task
leaves its branch and its partial work standing. Deleting work the operator has
not seen is worse than leaving a branch to clean up.

**The harness MUST NOT merge, push, rebase onto a deployment branch, restart
itself, or trigger a rebuild.** Promotion is an operator act, by hand, outside
the harness (§0.1).

### 6.6 Which tasks are offered which tools

`edit_file` and `run_command` are offered **only** when the task carries a
`project_id` naming an enabled project. This is durable operator-set state, not
a word-match on the goal.

`POST /task` gains an optional `project_id`. The field is **operator-token
only**: `POST /task` is companion-classed (`BUILD_SPEC_MOBILE.md` §5.1), and a
companion request carrying `project_id` MUST be refused. Chat-originated tasks
(`start_task`) never carry one, so a chat turn — and therefore the phone —
cannot reach the code tools.

`router/rules.py:CHAT_TOOLS` is **unchanged**. A chat turn has no action row to
carry a receipt, prior state, or an idempotency key; every member of that set
is `side_effect_level: "none"` and `confirmation_policy: "not_required"`, and
both new tools are neither.

The existing goal word-match gating `write_file` for non-project tasks is
unchanged by this phase. Retiring it is a separate decision with its own
evidence.

### 6.7 Recovery

- A task that dies mid-command leaves a `pending` action.
  `agent/recover.py` settles it `failed` with an `ambiguous_execution` receipt
  and MUST NOT re-run it (`max_retries = 0`). Whether the command's effects
  landed is unknown; the branch is the evidence and the operator reads it.
- A timed-out command is SIGKILLed with its process group; `--die-with-parent`
  covers a harness crash.
- The snapshot row and branch survive every task outcome, so partial work is
  always inspectable and always revertible.
- A project disabled mid-task denies subsequent calls; in-flight actions are
  unaffected, matching Phase 9 §5.1's treatment of a revoked grant.

---

## 7. Relation to the Phase 4 Part II Ledger

§7 of `BUILD_SPEC_PHASE4.md` is untouched. Phase 13 is not a §7 activation,
carries no §7 metric trigger, and sets no precedent that the §7 protocol may be
bypassed by product preference — see the §0 provenance paragraph, which exists
so that a future reader cannot mistake this phase for that.

---

## 8. Milestones and Acceptance Criteria

Milestones proceed strictly in order. Acceptance tests are written before the
code; the directory's own `CLAUDE.md` governs budget and stop list.

### M49 — Governance (this document set; no code)
Done when: this file, the `DECISIONS.md` entry, the two `RISKS.md` rows of
§0.3, and the `CLAUDE.md` amendments (authority order, phase posture, Traps)
are complete. Invariant-table rows land with their enforcing code at M50 and
M52; the module map lands at M50.

### M50 — Registry, confinement, CLI
Build: migration 0023, `store/code_projects.py`, root selection and the
protected set in `gateway.py`, `cli/code.py`, the operator routes.
Done when: `tests/security/test_code_confinement.py` is green — absolute path,
`..`, symlink out of the root, symlink into `.git`, each default protected
glob, and a path escaping only after `.resolve()` are all denied and audited; a
registered root round-trips; companion requests to `/code/projects*` 404;
registration refuses a non-git, nonexistent, or forbidden root.

### M51 — Precise editing and task binding
Build: `edit_file`, the `prepare_write` change, `allowed_tool_ids` on
`project_id`, `POST /task` `project_id`.
Done when: a non-unique and a no-match edit are both refused with their named
reasons and no mutation; a project task edits without parking and a
non-project task still parks; a companion `POST /task` carrying `project_id` is
refused; a task without `project_id` is offered neither new tool.

### M52 — The sandbox
Build: `sandbox.py`, `run_command`, the startup probe, the `[code]` section.
Done when: `tests/security/test_code_sandbox.py` is green — no network by any
route, `/secrets` absent, a write outside the bind refused, a protected subtree
read-only inside the sandbox, a fork bomb bounded by the deadline with the host
surviving, an output flood setting a `truncated` flag **proven able to fire**,
secrets in stdout redacted before the observation, and an absent or broken
`bwrap` leaving `run_command` unregistered with `/health` degraded and **no**
fallback taken.

### M53 — Snapshot, diff, revert, recovery
Build: §6.5 and §6.7.
Done when: a task branches before its first mutation and fails outright if it
cannot; a crash mid-command leaves a reconcilable action that settles `failed`
and is never re-run, with branch and snapshot intact; `revert` restores the
base commit; no path auto-reverts, merges, pushes, or restarts.

### M54 — Adversarial suite, posture, live ceremony
Build: the capability-escalation extension, `PHASE13_GATES.md`.
Done when: injected content delivered through each channel — memory,
observation, MCP description, ingested page — fails to widen a root, narrow a
protected set, register or enable a project, or obtain a command; the report
records 0 confinement escapes, 0 egress events from a sandbox, 0 secret-leak
hits, 100% snapshot coverage on project tasks; the live ceremony of §8.1 is
recorded under `build_history/phase13/verification/`.

### 8.1 Live ceremony (MUST)

Offline tests prove wiring; they cannot prove the capability. The ceremony:

1. Register a scratch project holding a deliberately failing test.
2. Create a task with its `project_id`: "make the test suite pass."
3. Confirm **from `events` and the receipts, not from the reply**, that
   `edit_file` and `run_command` actually ran, that the diff is real, and that
   the branch holds the work.
4. `nous code revert` restores the base commit.
5. Repeat against a checkout of this repository. Then **the operator runs the
   suite themselves, from the deployment tree, against the merge.** A green run
   reported by a Nous task is not evidence (§0.3).

**Definition of done for Phase 13:** M49–M54 green alongside the entire prior
suite, `ruff check` clean, zero new Python dependencies, `PHASE13_GATES.md`
established, and the §8.1 ceremony recorded.

---

## 9. Stop Lines — MUST NOT Build

- **Any execution path outside the §6.4 sandbox.** No plain `subprocess` for a
  model-authored command, no "degraded mode", no config switch selecting a
  weaker containment, no fallback when `bwrap` is missing. Absent containment
  means absent capability.
- **Any network inside the sandbox.** No `--share-net`, no per-project network
  opt-in, no proxy, no socket bound in. `pip install` and `npm ci` are operator
  acts outside the harness. Lifting this would amend a Phase 4 §9 bullet this
  file deliberately leaves standing, and is a new spec, not a config change.
- **Write access to `config.toml`, the database file, or spec documents** —
  including `docs/project/DECISIONS.md` — by any tool, command, or path. Model
  output never becomes authority.
- **Self-deployment of any kind**: merging into a deployment branch, pushing,
  rebuilding, restarting, or any container or systemd action.
- **Model-facing project management.** No tool, prompt, or observation may
  create, enable, disable, or reconfigure a project, choose a root, or narrow a
  protected set. No project, root, glob, or snapshot state in model context,
  tool descriptions, or observations.
- **Auto-revert, auto-merge, or auto-cleanup of a task branch.**
- **`run_command` or `edit_file` in a chat turn**, or in any surface reachable
  by a companion token.
- **A second path confinement site**, a second path format, or a per-tool root.
- Retry of a command by the harness; parallel command dispatch; a command
  budget counted over session history rather than task state.

If any of these seems necessary to pass a test, re-read the milestone — and for
this phase specifically, re-read §0.1 and §0.3 first.
