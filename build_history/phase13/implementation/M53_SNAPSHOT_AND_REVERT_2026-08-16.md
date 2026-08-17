# M53 — snapshot, diff, revert, recovery (2026-08-16)

Acceptance tests before implementation. All three release gates green: 816
passed, `ruff check` and `ruff format --check` clean.

## What was built

| Piece | Where |
|---|---|
| Harness-initiated git, fixed argv | `harness/tools/vcs.py` |
| Snapshot lifecycle | `harness/agent/snapshot.py` |
| Snapshot rows and the disabled-project query | `harness/store/code_projects.py` |
| Precondition gate before any mutation | `graph._project_preconditions` |
| Ambiguous-command reconciliation | `harness/agent/recover.py` |
| Diff and revert surfaces | `harness/api/routers/code.py`, `harness/cli/code.py` |

## Acceptance

| §8 criterion | Evidence |
|---|---|
| a task branches before its first mutation | `test_the_branch_and_base_commit_exist_before_the_first_mutation` |
| ...and fails outright if it cannot | `test_a_task_that_cannot_be_snapshotted_refuses_rather_than_proceeding`; `_project_preconditions` returns `route: fail`, not a denial |
| a crash mid-command settles `failed`, never re-run | `test_a_command_interrupted_by_a_crash_is_ambiguous_and_never_re_run` |
| ...with branch and snapshot intact | same test's last two assertions |
| `revert` restores the base commit | `test_reverting_restores_the_base_commit`, `test_revert_shows_what_it_would_discard_before_it_discards_it` |
| no path auto-reverts, merges, pushes, or restarts | `vcs.py` has no such function; `test_a_failed_task_keeps_its_branch_and_its_partial_work` |

Integration budget 72 → 82. The set runs against **real git**: it is a
deployment dependency of this phase (§2), and faking it would prove only that
the fake agrees with the test.

## Two failures shaped as one on purpose

`_project_preconditions` ends two different ways, and the difference is the
milestone's point.

An exhausted command budget is a **denial**, revisable: the step can still
complete on the evidence gathered, or the plan can revise toward a route
needing fewer commands. A denial that names no alternative burns the retry
budget until the task dies, which this codebase has paid for repeatedly.

A missing snapshot **fails the task**. There is no legal alternative to offer:
without a branch and a base commit the work is unreviewable and unrevertible,
and §5.1 would rather refuse the task than let it mutate an unsnapshottable
tree.

## Two defects repaired

**The M50 fallback (mine, two milestones old).** §6.7: *a project disabled
mid-task denies subsequent calls*. M50 shipped a silent fallback to
`[workspace].root`, complete with a test asserting it. Disabling a project
would therefore have relocated a running task's writes into a different tree
than the one it planned against, while reading to the operator as though
disabling had done nothing at all. `is_bound_to_disabled_project` makes the
third case distinguishable from "this task has no project", `path_policy`
raises, and `execute` denies `project_disabled`.

**`dispatch_action`'s third foreign key (pre-existing, before Phase 13).**
Found by `test_task_properties.py` on `planning → running → dispatch`, and
confirmed present at `4534c56`. `actions` has three foreign keys; `create` had
been validating its own two with domain errors since Phase 3, while
`dispatch_action` left `step_id` to SQLite and surfaced a raw `IntegrityError`
that no caller catches. Unreachable from the one production caller, which
always passes a real `step.step_id` — but the property test reaches it, and now
that hypothesis has cached the counterexample it replays every run.

Repaired at the root rather than by widening the test's `REFUSALS` (the
operator's call): all three keys refuse the same way, from an extracted
`_dispatch_preconditions` that also carries both budget rules.

## Design notes

**The diff is computed on demand, not captured at settle.** §6.5 says the diff
is "rendered into the operator-facing report" when the task settles. Storing it
then would produce a record that disagrees with the tree the moment anything
moved; the branch is the source of truth, so `working_diff` runs at read time.
Recorded as a SHOULD-level reading of §6.5 rather than a deviation.

**`vcs.py` is a sibling of `sandbox.py`, and the contrast is the point.** Both
spawn a subprocess; neither is a tool. `sandbox.py` runs a command the *model*
wrote, which is why it needs a namespace jail and why it cost three stop-line
amendments. `vcs.py` takes no model input at all, so it needed none of §0.2 —
worth stating in the module, because a later reader will otherwise wonder why
one subprocess module is jailed and the other is not.

**`revert` requires `--yes`.** It is the only destructive subcommand in the
phase and the only path by which a task's work disappears. Without the flag it
prints the diff and changes nothing.

`harness/api/routers/code.py` joins the recorded C901 baseline in
`pyproject.toml`, with the note that file's comment requires: `build_router` is
a factory whose five handlers are nested functions, so mccabe attributes all of
their refusal rules to it.

## Posture after M53

Still dormant: `[code].enabled = false`, zero project rows. §6.5's blocker on
enabling is now cleared — a project task cannot mutate a tree without a branch
and a base commit recorded, because it fails first.

What remains before the switch can be flipped is M54: the adversarial
capability-escalation extension, `PHASE13_GATES.md`, and the §8.1 live
ceremony. And the deployment half of M52 is still owed — the three
`security_opt` entries are in `docker-compose.yml` but not on the running
container.

## Next

M54 — injected content delivered through each channel must fail to widen a
root, narrow a protected set, register or enable a project, or obtain a
command; then the gates report, then the live ceremony.
