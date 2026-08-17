# M51 — precise editing and task binding (2026-08-16)

Acceptance tests before the implementation, per §8. All three release gates
green: 779 passed, `ruff check` and `ruff format --check` clean.

## What was built

| Piece | Where |
|---|---|
| `edit_file`, `apply_edit`, `MUTATING_FILE_TOOLS` | `harness/tools/code.py` |
| Two closed input reasons | `harness/tools/registry.py` |
| Registration clears the park; edit intent hashing | `harness/agent/execution.py:prepare_write` |
| Mutating-tool sweep | `harness/agent/graph.py`, `harness/agent/recover.py` |
| Project-gated tool offering | `harness/agent/plan.py:allowed_tool_ids` |
| Operator-only `project_id` | `harness/api/routers/tasks.py`, `harness/api/dependencies.py` |
| Conditional registration | `harness/tools/builtin.py`, `harness/api/services.py` |

## Acceptance

| §8 criterion | Evidence |
|---|---|
| a non-unique and a no-match edit are refused with named reasons, no mutation | `tests/unit/test_edit_file.py` — both assert `reason` *and* that the file is byte-identical |
| a project task edits without parking; a non-project task still parks | `test_registration_clears_the_per_edit_park_and_only_that`, comparing the same relative path existing in both roots so the project is the only variable |
| a companion `POST /task` carrying `project_id` is refused | `test_a_companion_token_cannot_bind_a_task_to_a_source_tree` |
| a task without `project_id` is offered neither new tool | `test_the_new_tools_are_offered_only_to_a_project_task` |

Budgets: unit 45 → 53, integration 60 → 71, security 70 → 71.

## Four decisions worth recording

**Ambiguity is the fault, not multiplicity.** `expect_count` defaults to 1 and
may be raised. A model that states how many occurrences it expects has
demonstrated it knows what it is changing; one that does not, and hits three,
is guessing. Both failures collapse to `edit_match_not_unique` because both are
fixed the same way — quote more surrounding lines — and a reason the caller
cannot act on buys nothing.

**`apply_edit` is called by exactly two callers and computes once.**
`intent_hash` is the sha256 of the intended *resulting* bytes, which
`agent/recover.py` compares against the file after a crash. For an edit that
requires computing the result at prepare time. Two implementations of one edit
would let a reconciled write differ from the write that was intended, so the
prepare step and the handler share the function.

**`edit_file` carries no idempotency key of its own.** Its precondition is the
old text being present, and its own success removes it. A retry after an
interrupted edit therefore fails closed with `edit_no_match` rather than
double-applying — a property of the tool's shape rather than of machinery
around it, asserted so a later refactor cannot quietly remove it.

**Registration clears the park and nothing else.** Implemented as
`requires_confirmation = target.exists() and task.project_id is None`, which is
the existing dynamic mechanism used as designed rather than a new branch. The
test asserts the negative half — the root and the protected floor are unchanged
— because "cleared a confirmation" and "granted authority" are one edit apart.

## The sweep

Four sites decided something from the literal `"write_file"`:

| Site | Was | Now |
|---|---|---|
| `graph.py` prepare node | `tool_id == "write_file"` | `in MUTATING_FILE_TOOLS` |
| `graph.py` prior-state loader | same | same |
| `execution.py` target-changed check | same, and `gateway.workspace` for the root | set, and `gateway.path_policy(...).root` |
| `recover.py` reconciliation | same, and `workspace_path` for the root | set, and the task's project root |

Reconciliation needed the root change independently of `edit_file`: looking for
a project task's written file under `[workspace].root` would have reconciled
every one of them as `write_failed_no_matching_effect`, which is a wrong receipt
on a write that actually landed. Its receipt now sizes the file from the file
rather than from `arguments["content"]`, which `edit_file` does not carry.

`graph.py` also gained a `ToolInputError` branch in the prepare node: an edit
that cannot be computed is a *revisable* denial (`invalid_input:edit_no_match`
means "quote more lines"), not a policy denial the model should stop trying
against.

## What was deliberately not done

The pre-Phase-13 goal word match still gates `write_file` for tasks without a
project. It is a guess at intent of the kind `router/rules.py` already removed
once, but retiring it changes behavior for every non-project task and needs its
own evidence; it is not a rider on this milestone. `PROJECT_ONLY_TOOLS` already
names `run_command` so the M52 gate exists before the tool does.

## Addendum — what opencode's edit tool taught, and what was declined

Reviewed `sst/opencode` `packages/opencode/src/tool/edit.ts` at the operator's
request after M51 landed. Its nine replacers, in order: Simple, LineTrimmed,
BlockAnchor, WhitespaceNormalized, IndentationFlexible, EscapeNormalized,
TrimmedBoundary, ContextAware, MultiOccurrence.

Sorted by the only question that matters — *can this relaxation select text the
model did not quote?*

| Tier | Relaxation | Can select unquoted text |
|---|---|---|
| Simple | none | no |
| TrimmedBoundary / IndentationFlexible / LineTrimmed | layout only, tokens preserved | no |
| WhitespaceNormalized | collapses whitespace runs | yes — `a  b` ≡ `a\nb` |
| EscapeNormalized | unescapes `\n`, `\t`, `\"` | yes — alters string literals |
| BlockAnchor | first/last line anchor, middle ≥0.65 Levenshtein | **yes, proven** (#2433) |
| ContextAware | first/last anchor, ≥50% middle lines | **yes, worse** |
| MultiOccurrence | `replaceAll` | n/a |

Adopted: the `edit_no_change` refusal. Measured but not applied: the two layout
tiers, via `match_diagnostics` and the `edit_match_shadow` event. Not measured
and not adopted: everything below the layout line.

Declined with reasons: `replaceAll` (our `expect_count` is stricter — it makes
the model assert what it means rather than guessing "all of them"), and
empty-`old_text` file creation (folds two tools into one; `write_file` exists).

Recorded for the day a tier is adopted, and written into §6.3 so it binds then
rather than being rediscovered:

- Matches MUST be counted under the tier that found them. opencode's #1261 is
  the counter-example: its top-level check counts exact occurrences while its
  replacers match relaxed ones, so a relaxed strategy yielding two
  whitespace-variants of one block passes a uniqueness check measuring
  something else.
- `isDisproportionateMatch` — reject a span exceeding
  `max(oldLines + 3, oldLines * 2)` lines or `max(len + 500, len * 4)`
  characters. A cheap backstop against the fuzzy failures; buys nothing while
  matching is exact, so not built.

## Posture after M51

Still dormant: `[code].enabled = false`, zero project rows, and with the switch
off `edit_file` is absent from the registry entirely — a plan naming it cannot
reach it however it is written. No command can run: `run_command` is M52.

## Next

M52 — `sandbox.py`, `run_command`, the startup probe that fails closed, and the
`[code]` command keys. §6.4.2's three `security_opt` relaxations must be applied
to the deployed container and re-probed there, not assumed from the M49 probe.
