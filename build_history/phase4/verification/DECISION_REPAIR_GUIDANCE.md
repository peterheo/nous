# Verification: decision repair guidance

## Offline

`tests/maintenance/test_decision_repair_guidance.py`:

- `test_every_reachable_rejection_has_guidance` and
  `test_no_guidance_entry_is_unreachable` pin the mapping against the set of
  identifiers `decide` can actually end an attempt on, in both directions. A
  missing entry silently falls back to generic text; a stale entry is a
  no-op — the pair catches drift either way.
- `test_guidance_is_prose_rather_than_the_identifier`, parametrized over every
  identifier, asserts the text is not the identifier and reads as a sentence.
  Naming the offending field is allowed (`step_id` legitimately appears in its
  own guidance); handing over the bare identifier is what the defect was.
- `test_the_raised_identifiers_all_resolve` drives
  `validate_decision_document` into six real rejections and asserts each
  resolves to a specific entry rather than the fallback, which guards the join
  between the raise sites and the mapping keys.
- `test_the_all_steps_complete_rejection_names_finish_and_revise_plan` pins the
  rejection that killed `task_380154df`: the text names both legal decisions and
  says a partial answer is still a finish.
- `test_the_recorded_event_keeps_the_code_and_carries_the_guidance` drives the
  real `record_decision_failure` node against a temp database and asserts the
  `invalid_decision_output` payload holds both the identifier and the exact text
  the model was sent.

Four existing tests in `tests/m9` asserted the identifier appeared in the repair
prompt. Those assertions encoded the defect, so they now assert the
corresponding guidance instead; their intent — that the prompt names the
specific rejection — is unchanged.

Full offline suite: **781 passed, 2 deselected** in 23.66s. `ruff check .`
clean; `ruff format --check .` reports 236 files formatted.

## Not verified live

No live run. The change is prompt text on a path the offline suite already
drives end to end through `run_iteration` with a fake model, and the identifier
set is pinned in both directions, so a live check would only confirm that a real
model reads English. The next real task that hits a decision rejection will show
the guidance in its `invalid_decision_output` payload, which is the thing worth
watching.
