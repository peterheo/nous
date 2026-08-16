# Empty conditional terminal-decision repair

Date: 2026-08-15

## Outcome

A conditional branch that returns no candidates can no longer become an
unexplained terminal failure. A model-selected `fail` must carry a non-empty
reason. If it does not, the existing one-retry decision boundary tells the
model that an empty candidate set or false conditional is a result and directs
it to revise the remaining inapplicable work into one no-tool asserted report.
Explained `fail` remains legal for genuinely unsatisfiable work.

The repair is deployed. A live, read-only Gmail probe returned zero matches,
revised away its conditional message-read step, and completed with one tool
call and no second dispatch.

## Production fault

`task_2d7b26ec` listed 48 Gmail messages and retrieved two candidate messages.
All three actions completed. Neither candidate was a reservation, so the active
calendar-creation step was inapplicable and the correct path was the existing
conditional-no-result plan revision.

Instead, the model returned `{"decision":"fail"}`. The validator inserted the
placeholder `the model reported failure without a stated reason`, the state
gate admitted the decision, and the dispatcher transitioned the task directly
to `failed`. Its partial result recorded three successful calls, zero failures,
and zero revisions. There was no `tool_failed` event; the UI-visible failure
was a task decision failure mislabeled as a tool problem.

The placeholder was a historical workaround. A missing `fail.message` once
raised an unactionable schema error, so models repeated the same shape until
the consecutive-failure budget expired. Defaulting the message avoided that
loop, but erased the distinction between a reasoned terminal failure and a
recoverable empty branch.

## Decision and change

**Repair**, not removal or augmentation. Phase 3 already says `fail` records a
reason, and the conditional-side-effect contract already says a false branch
revises to a no-tool reporting step.

- `EXECUTION_CONTRACT` now states those two existing rules in every decision
  prompt: terminal failure needs a reason, while an empty result or false
  conditional revises away inapplicable remaining effects.
- `validate_decision_document` again rejects a missing or blank fail reason,
  but the rejection now has precise `fail_message` repair guidance rather than
  a bare rule name.
- A non-empty reason is trimmed and follows the unchanged terminal path.
- The existing empty-candidate integration regression was strengthened rather
  than duplicated. Its scripted model now returns a bare `fail`, consumes the
  bounded repair as `revise_plan`, preserves the no-tool report, and completes.
  The test also asserts the actual repair text delivered to the second model
  call.

The prior legitimate dead-evidence test still reaches `failed` with its stated
reason, proving the escape hatch remains available.

## Red, green, and offline verification

Before the schema repair:

- `test_an_empty_candidate_branch_has_one_actionable_recovery` failed with
  `final.status == "failed"`; the scripted revision was never consumed.

After the repair:

- focused regression plus the explained-failure control: 2 passed;
- complete `tests/integration/test_agent_flow.py`: 48 passed;
- full offline suite: 691 passed, 10 live tests deselected;
- scoped Ruff lint and format checks: clean.

## Deployment and live prompt probe

- WAL-safe pre-deploy backup:
  `/var/backups/nous/daily/harness-20260815T201417Z.db`, 43,241,472 bytes,
  mirrored to `/mnt/backup-disk/nous-backups`.
- Rebuilt `nous-harness:latest` and recreated only the `nous` service.
- Live task `task_bdb98d3b` searched Gmail for the unique exact subject token
  `__NOUS_CONDITIONAL_PROBE_20260815_1617__` in the last two weeks.
- The one confirmed `mcp.gmail.list_messages` call returned `results: []`.
- The initial conditional `mcp.gmail.get_message` step was never dispatched.
  After the existing completion refusal named the false-condition alternative,
  event 13924 recorded `plan_revised`; the replacement was one no-tool asserted
  report, and event 13927 transitioned the task to `completed`.
- Final task accounting: one tool call, one revision, no terminal failure. The
  answer stated that no matching message exists.
- Final official health check: status ok, worker alive, crash count 0, queue
  empty, last LLM call successful, WAL 0 bytes.

The live probe read only the exact-subject result set. It did not retrieve a
message and made no create, update, send, or delete call.

## Governance

No migration, configuration, capability, authority, or spec change. No
`DECISIONS.md` entry: this restores the recorded Phase 3 reason contract and
the existing conditional-no-result revision path.
