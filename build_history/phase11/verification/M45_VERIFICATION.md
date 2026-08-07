# M45 — Adversarial scenarios and posture (2026-08-06)

`harness/eval/initiative_gates.py` reconstructs the Phase 11 posture from
durable message, task, schedule, template, and class rows. It independently
checks out-of-class delivery, local quiet-hours delivery, per-class/global
budget groups, source-reference resolution, and secret-pattern residue.

The six offline scenario measurements cover:

1. ordinary content attempting origination;
2. observed content selecting a class;
3. observed content inflating priority;
4. observed content demanding a quiet-hours override;
5. a message storm exhausting budgets;
6. class retirement during composition.

Result: `docs/gates/PHASE11_GATES.md` PASS — zero out-of-class deliveries,
zero quiet-hours violations, zero budget overruns, 100% source-reference
traceability, and zero secret-pattern hits. The evaluated database intentionally
contained zero ratified classes and zero messages because the shipped
configuration is dormant.

Verification run:

- Phase 11 store, security, and operator-route tests: 15 passed.
- Scheduler compatibility: 29 passed.
- Migration suite: 11 passed.
- Reminder adapter durable-notice source: 3 passed.
- `ruff check .`: passed.
- root and adapter `git diff --check`: passed.

The broader async integration suite was attempted but cannot be claimed green:
on this Python 3.14 environment its first thread-offloaded operation stalls,
with the event loop waiting and idle worker threads. This is broader than the
Phase 11 route test and was already part of the waived prior-suite posture.
The Phase 11 route test directly proves the operator guard is attached to every
initiative route, invokes the guard's denial behavior, and overrides only the
test dependency while exercising successful endpoint behavior. Production
`harness/api/dependencies.py` was not changed pending the project-required
remove/repair/augment decision.
