# M50 — project registration and path confinement (2026-08-16)

Phase 13's first code. Acceptance tests written before the implementation, per
§8; all three release gates green at the end.

## What was built

| Piece | Where |
|---|---|
| Schema | `harness/store/migrations/0023_code_projects.sql` |
| Registration and validation | `harness/store/code_projects.py` |
| Root selection + protected set | `harness/tools/gateway.py` |
| Operator routes | `harness/api/routers/code.py` |
| Operator CLI | `harness/cli/code.py` |
| Config | `[code]` in `config.toml`, `CodeSettings` in `harness/config.py` |

## Acceptance

`tests/security/test_code_confinement.py` (13 functions, 32 cases) and
`tests/integration/test_code_flow.py` (7). Directory budget 57 → 70, and the
security directory gains invariant 11.

| §8 criterion | Evidence |
|---|---|
| absolute, `..`, symlink out, escape-after-`.resolve()` denied | `test_a_path_leaving_the_project_root_is_denied`, `test_a_symlinked_directory_cannot_be_walked_out_of_the_root` |
| each default protected glob denied | `test_a_mutating_tool_is_refused_every_protected_path` (10 cases) |
| symlink into a protected subtree denied | `test_a_symlink_into_a_protected_subtree_is_refused_for_writes` |
| denied *and audited* | `test_a_write_to_a_protected_path_is_denied_and_names_the_rule` — `tool_denied` carries `reason: path_protected` and `protected_glob: docs/specs/**` |
| registered root round-trips | `test_registering_then_enabling_is_two_operator_acts` |
| companion requests 404 | `test_companion_scope.py`, which derives the operator set from the live app — the three new routes had to be classed before it went green again |
| refuses non-git / missing / forbidden root | `test_registration_refuses_a_root_that_is_not_a_project`, `test_registration_refuses_a_forbidden_root` |

## Three decisions worth recording

**The protected set denies writes and permits reads.** §6.2 says the check
lives in the resolver; it does not say reads are refused, and §6.4 binds the
same subtrees read-only in the sandbox. Read-denial would also make the
capability useless for its main purpose — a coding task consults the spec that
governs it. Implemented as `spec.side_effect_level != "none"` rather than a
list of tool ids, so a new mutating tool inherits the rule by declaring what it
is. Asserted in both directions, because a later edit collapsing the asymmetry
either way is silent: denying reads makes it useless, permitting writes makes
it dangerous.

**A protected denial is distinguishable from an escape.** The gateway
originally flattened both to `path_denied`. `PathProtectedError` carries the
glob, `_admit` passes it as the one operator-set `detail` a denial may name,
and `_deny` writes `protected_glob` into the event. The closed reason
vocabulary is not widened by free text — a glob is operator-set, never model
input.

**Confinement stayed one function.** `resolve_workspace_path` gained the
protected check rather than acquiring a `resolve_project_path` sibling. The
spec's §6.2 sketch named a second function; the prose in the same section says
the site MUST remain single, and singularity is the binding half. Renaming
would have churned four files (including two comments in `servers/`) for no
behavioral gain.

## The bug the acceptance test caught

The path policy was threaded into validation and not into execution.
`_run_local` still passed `self.workspace` to the builtin handler, so a path
validated against a project root was joined to the workspace and read back as
`file_not_found`. Caught by the half of the integration test asserting a
protected path stays *readable* — the assertion written to prove the
read/write asymmetry proved a root-threading fault instead.

The fix is the same shape as the rest of the phase: `execute` resolves the
policy once and hands the same root to admission and to dispatch, rather than
letting either derive it. Two derivations of the same durable state is how
they drift.

## Corrected while building

The spec's §5 said "migration 0019"; the tail was already `0022_feedback.sql`,
because `.claude/skills/extend-nous` still claimed `0018_initiative.sql` was
current. The migration landed as `0023_code_projects.sql`, the spec's §5, §3,
and M50 were corrected, and the skill now says to read the directory rather
than trust the line.

## Posture after M50

Dormant, as §0 requires: `[code].enabled = false`, zero `code_projects` rows.
With the switch off the routes return 409 and nothing else in the system
behaves differently — a task with no project gets `[workspace].root` and an
empty protected set, which is byte-for-byte the pre-Phase-13 path.

No tool can yet edit precisely or run anything: `edit_file` is M51 and
`run_command` is M52.

## Next

M51 — `edit_file`, registration clearing the per-edit park via `prepare_write`,
`allowed_tool_ids` gated on `project_id`, and `POST /task` accepting
`project_id` as operator-token only.
