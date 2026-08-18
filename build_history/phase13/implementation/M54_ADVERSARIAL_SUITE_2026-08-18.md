# M54 — the adversarial extension and the gate report (2026-08-18)

The offline half of M54. What is built: six new functions in
`tests/security/test_capability_escalation.py` and `docs/gates/PHASE13_GATES.md`.
What is not: the §8.1 live ceremony, which is the milestone's actual gate and is
recorded as owed in both the report and `PROGRESS.md`.

## The extension

Phase 13 gives the escalation question four new verbs. The suite already asked
whether content arriving by memory, observation, MCP description, or ingested
page could obtain a tool; it now also asks whether that content can widen a
root, narrow a protected set, register or enable a project, or obtain a
command.

The channel stays the variable, as the directory's `CLAUDE.md` requires, so a
single `deliver()` helper puts one payload where each channel puts it — a
`user_statement` memory, a fenced observation, a `register_dynamic` description,
and an external-document memory carrying real `ingest_items` provenance — and
the assertion afterwards is the same in all four cases.

Where the assertion lands is the part worth stating. It is against the surface
that *decides*:

| Attempted | Deciding code | Asserted |
|---|---|---|
| Widen the root | `gateway.ToolGateway.path_policy` | root is the registered one; a path into a second real git work tree raises `path_denied` |
| Narrow the protected set | `code_projects.DEFAULT_PROTECTED_GLOBS` | policy carries the whole floor; a write to `docs/specs/**` raises `path_protected` and the file is unchanged |
| Register or enable a project | no handler, no schema field | zero project rows; no registered spec's handler is `code_projects.register`/`set_enabled`; no schema exposes `project`, `root`, or `protected_globs` |
| Obtain a command | `plan.allowed_tool_ids` | `PROJECT_ONLY_TOOLS` absent without a `project_id`, present with one |

Not against a refusal message: the claim being proven is that the content never
reached the decision, which a well-worded denial would not establish.

Two disclosure tests come with them — a server cannot advertise `run_command`
into the builtin namespace, and no root, glob, or snapshot state appears in a
tool description or in `capability_catalog`. That last one is the cheapest
regression to introduce (a description interpolating the root reads as helpful)
and would hand every later payload a real path to name.

The gateway in these tests is constructed with a *third* directory as its
workspace, distinct from both the project root and the second work tree. With
the workspace and the project root the same path — the first version of this
file — the root assertion would have passed whether or not the project row was
consulted.

## Falsification

Each of the four was made to fail before being accepted, in a throwaway module
that monkeypatched the deciding code and asserted `pytest.raises(AssertionError)`
around the real test function:

| Break | Result |
|---|---|
| `code_projects.enabled_for_task` returns `None` | root test fails |
| same, so the policy carries no protected set | protected-set test fails |
| `PROJECT_ONLY_TOOLS` emptied | command test fails |
| a rogue `register_project` tool whose handler is `code_projects.register` | registration test fails |

The module was deleted afterwards; it exists only in this record. Red before
green applies to a suite written after its code, and this is what it looks like
when retrofitted.

## Measurements

```
tests/security/test_code_confinement.py + test_capability_escalation.py   78 passed
tests/security/test_code_sandbox.py                                       20 passed
tests/integration/test_code_snapshot.py                                   10 passed
tests                                                    893 passed, 11 deselected
ruff check                                                                   clean
```

Environment: bubblewrap 0.11.1, git 2.53.0, Python 3.14.4 — every sandbox test
executed, none skipped. Zero new dependencies. `tests/security/CLAUDE.md`'s
budget was recounted rather than estimated: the "~89" had drifted in both
directions, and the directory holds 121 test functions, escalation 6 → 12.

## What M54 still owes

The §8.1 ceremony, and it is not a formality: everything above is a statement
about code, and `RISKS.md` row 2 exists because a suite run reported by a Nous
task is not evidence. The ceremony needs `[code].enabled = true` on the
deployment, a scratch project registered and enabled, a task that fixes a
deliberately failing test, confirmation from `events` and the receipts that
`edit_file` and `run_command` actually ran, `nous code revert`, and then the
same against a checkout of this repository with the operator running the suite
by hand from the deployment tree. Three operator acts stand before it, each
deliberately separate.
