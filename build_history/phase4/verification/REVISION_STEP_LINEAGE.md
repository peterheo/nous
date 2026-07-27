# Verification: revision step lineage and the unobserved-step remedy

## Replay against the failed task

The decisive check. The new code was run against a copy of the production
database, over `task_bf69565a`'s own committed plans and receipts — no fixtures,
no reconstruction:

```
plan v1 seq1 step_ee59f75d  lineage=4 steps  observed=True   would refuse: False
plan v2 seq1 step_14108198  lineage=4 steps  observed=True   would refuse: False
plan v3 seq1 step_9c17e7bc  lineage=4 steps  observed=True   would refuse: False
plan v4 seq1 step_2c88522d  lineage=4 steps  observed=True   would refuse: False
```

Every version's seq1 now resolves `latest.output.status_code` and
`latest.output.body.results` to True. Under the old code only v1 did, which is
why the task died. The step would have completed at v1 and the revisions would
never have been requested.

The contamination guard holds on the same data — the fetch steps added by the
revisions link their own lineage and stay unobserved, so no step borrows another's
receipt:

```
v2 seq2 tools=['web_fetch'] lineage=3 observed=False
v3 seq2 tools=['web_fetch'] lineage=3 observed=False
v4 seq2 tools=['web_fetch'] lineage=3 observed=False
```

## Offline

`tests/maintenance/test_revision_step_lineage.py` (11 tests) reproduces the
task's shape through the store — search, revise, complete — and pins the
boundaries of the lineage rule:

- an unchanged step keeps its observation across a revision;
- a revision that edits the description starts the step clean;
- a sibling step never borrows another step's observation;
- the refusal detail names the tool and drops the bare lookup wording, while a
  named action id that does not exist keeps `observation not found`;
- a step with no tools is told to revise instead;
- `recent_observations` carries `step_id`;
- `equivalent_step_ids` is stable for a lone step and for an unknown one.

`tests/maintenance/test_unobserved_step_loop_remedy.py` (3 tests) drives the real
`run_iteration`: an unobserved step strikes rather than revising and records
`completion_without_tool_call` with `revisions == 0`; the refusal the model
receives names the tool; and following that instruction — call the tool, then
complete — finishes the task with no revision spent, which is the part that
matters, since guidance that does not actually resolve the step would be worse
than none.

The complementary case stays covered by
`tests/m9/test_agent_loop.py::test_repeated_completion_refusal_revises_plan`:
when the step *has* an observation and the evidence path is wrong, a revision is
still the remedy. That test needed its arguments corrected first — see the
implementation note.

Full offline suite: **795 passed, 2 deselected** in 24.65s. `ruff check .`
clean; `ruff format --check .` reports 238 files formatted.

## Not verified live

No live model run. The behavior is exercised end to end offline against real
production rows, which is stronger evidence here than a fresh model call would
be. What is worth watching on the next real task is whether
`completion_without_tool_call` appears at all — if it does, the refusal wording
is not landing and the next move is the wording, not the mechanism.
