# Stage D — Verified answer claims

- **Date:** 2026-07-25
- **Scope:** plan Stage D items 1–4 (enqueue, support links, injectable claims,
  confirmation promotion). Stage C skipped; Stage E not built.
- **Authority:** `docs/plans/TOOL_AND_ANSWER_MEMORY_IMPLEMENTATION_PLAN.md`
  under operator direction, recorded in `DECISIONS.md` 2026-07-25.
- **Code verdict:** implemented and verified offline.
- **Live verdict:** not deployed. Lands dormant
  (`answer_distillation_enabled = false`).

## What was built

Tests first (40 acceptance tests in `tests/answers/`), then:

| Component | Purpose |
|---|---|
| `harness/store/migrations/0013_answer_claims.sql` | widen `artifact_type` to admit `answer_claim` |
| `harness/memory/answers.py` | field extraction, typed verification, rendering, distillation, confirmation |
| `harness/jobs/worker.py` | `distill_answer` job branch |
| `harness/agent/loop.py` | enqueue on task completion, in the transition transaction |
| `harness/store/tasks.py` | additive `after_event` transition hook |
| `POST /memory/{id}/confirm` | operator-only promotion to `user_statement` |
| `[artifact_memory]` answer keys | dormant switch, shadow default, placeholders |

## Notable choices

**Typed verification, not span verification.** The plan's §6.2 check — does the
cited span appear verbatim in the receipt — proves a quote is real but not that
it supports the claim. A model can cite a true field and state a false value
against it. Making the claim itself typed closes that gap: the comparison is
"does this parsed value equal the receipt's field," which is decidable.
`test_a_wrong_value_on_a_real_field_is_rejected` is the regression test for
precisely the case a span check would admit.

**The model never writes prose into memory.** The proposal schema has no
free-text field. The stored value comes from `_render`, and its human label
from `humanize(field_path)`. The model's discretion is confined to *which*
field matters and what `subject_key` to file it under, and the subject key is
pattern-constrained to lowercase dotted form. This is what makes an injectable
`assistant_claim` defensible: nothing the model wrote is what gets injected.

**Strings are not citable at all.** Only numbers, booleans, and ISO-8601
timestamps. This is the containment boundary — a search or fetch receipt is
attacker-controlled text, and a citable string field would carry it into memory
with the verifier's endorsement. It costs recall (no counts asserted only in
prose, no synthesis across receipts) and that cost was accepted for v1.

**Shadow mode instead of a non-injectable fallback.** The plan wanted
unsupported claims stored with `injection_allowed = false`, but the `memories`
CHECK from `0006_ingest.sql` requires `injection_allowed = 1` on every
non-external row — a non-injectable `assistant_claim` cannot exist. Verification
is therefore the only gate, and precision review happens through
`answer_claim_shadow` events with no durable write.

**Support is scoped to the task being distilled.** `citable_fields` reads only
completed actions of that task, so a claim cannot borrow evidence from
unrelated history.

**Enqueue rides the transition transaction.** `after_update` runs before the
transition event exists, so the job could not cite it. Rather than reorder that
hook — it has other callers — `transition` gained an additive `after_event`
hook that runs after the event is appended, inside the same transaction.

## How it was verified

- `tests/answers/test_receipt_fields.py` — strings excluded including a prompt-
  injection title; booleans not confused with numbers; nested paths; failed,
  truncated, and missing receipts yield nothing; field-count and depth bounds.
- `tests/answers/test_verification.py` — the entailment case above; exact float
  matching; equal instants across offsets verify and different instants do not;
  unknown action, unknown field, and unparsable values rejected; another task's
  actions are not citable.
- `tests/answers/test_distill_answer.py` — dormant spends no model call;
  shadow verifies without writing; a verified claim lands as an injectable
  `assistant_claim` whose value contains the rendered field, not model prose;
  provenance carries `task_result`/`event` primary and `action` supporting;
  re-distillation supersedes; claim cap; malformed subject key rejected;
  deterministic sensitivity upgrade; retention horizon; a task with no citable
  fields makes no model call; the prompt states the data is untrusted.
- `tests/answers/test_confirmation.py` — promotion to `user_statement` with a
  `confirmation` link; 403 to a tool-execution context; 409 on anything that is
  not a live assistant claim.
- `tests/answers/test_migration.py` — a calendar artifact seeded at version 12
  survives the rebuild with its indexes; the scratch table is gone; unknown
  artifact types still refused.
- Full offline suite: **663 passed**, 2 deselected (623 before this change).
  `ruff check .` and `ruff format --check .` clean.

## What was deliberately not built

Stage C (reminder projection, adapter registry) and Stage E (expiry
maintenance, re-distillation controls, backfill). Chat-turn distillation: the
plan names committed turns as well as task results, but supporting receipts
live on tasks, so turns have nothing to verify against and were left out rather
than stubbed. No retrieval or ranking change was made; claims enter retrieval
through the existing `assistant_claim` path at the bottom of the trust order.

## Before this may be enabled

1. Flip `answer_distillation_enabled = true` leaving shadow on; review
   `answer_claim_shadow` events for precision on real traffic.
2. Confirm or replace the placeholder thresholds against that data in
   `DECISIONS.md`.
3. Only then set `answer_distillation_shadow = false`.
4. Cut the MINOR version bump at that boundary, per `CLAUDE.md` versioning.
