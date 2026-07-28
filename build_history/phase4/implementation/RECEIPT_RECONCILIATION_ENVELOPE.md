# Implementation: reconciliation evidence stops moving the tool payload

Ninth entry in the 2026-07-24.. recovery-failure series, and the first that
changes a durable schema rather than a message. It is the defect left
underneath the eighth (`CRITERION_NOT_YET_DECIDABLE_REPAIR.md`, commit
`7e27eb9`): that one fixed the refusal prose for `task_91235450`; this one
fixes the envelope the criterion was written against.

Planned in `docs/plans/RECEIPT_RECONCILIATION_ENVELOPE.md` (approach A,
ratified 2026-07-28). Governance is the `DECISIONS.md` entry
*"Reconciliation evidence is a sibling of the tool payload, not a wrapper
around it"* plus the amendment it names in `BUILD_SPEC_PHASE5.md` §6.5.

## What was wrong

`harness/agent/execution.py` rewrapped the receipt of any tool that is
`receipt_class == "verifiable"` **and** `side_effect_level == "external"`
**and** `confirmation_policy == "always"`:

```python
output={"result": result.output, "reconciliation": reconciliation["evidence"]}
```

`plan.py` `_OBSERVATION_GUIDANCE` teaches three envelope shapes, all rooted at
`latest.output.<field>`. There was a fourth, one level deeper, and it was
taught nowhere. Three facts made it bite rather than lurk:

- Every external mutation currently holds `confirmation_policy: "always"`,
  because the Phases 9–12 §0.2 amendments are inoperative text. The rewrap was
  the normal case for side-effecting tools.
- `_SIDE_EFFECT_GUIDANCE` *requires* a deterministic or observational
  criterion on every step through the final side-effect step, so the planner
  is compelled to write an observational criterion for exactly this tool
  class.
- `task_91235450` wrote `latest.output.mcp_result.id` — the path the guidance
  instructed.

## The change

`reconciliation` is a sixth top-level key of the receipt envelope. `output`
carries the tool's own payload untouched.

```python
{"ok": …, "output": <tool output>, "error": …,
 "tool_id": …, "truncated": …, "reconciliation": <evidence>}
```

The decisive property is not today's bug — both candidate approaches fixed
that equally — but drift: Phases 9–12 exist in part to move ratified mutations
off `confirmation_policy: "always"`, and under the old shape the day that
flipped for a tool, its receipt silently reshaped and every criterion written
against it broke. `output` is now policy-independent.

Files:

- `harness/tools/receipts.py` — the sixth key, plus `tool_output` and
  `reconciliation_evidence`, the two readers that accept both generations.
  Legacy detection is exact key-set equality on `{"result", "reconciliation"}`
  or `{"reconciliation"}` — the shapes `execution.py` actually wrote — so
  `calculate`, which legitimately returns a `result` field, is not unwrapped.
- `harness/tools/gateway.py` — `ToolResult.receipt(reconciliation=…)`, so the
  envelope keeps one constructor and `ToolResult` does not grow a field the
  gateway never sets. Also `verify_action`, which now passes the evidence
  through `observation.normalize` before returning it (see below).
- `harness/agent/execution.py` — the first-pass write site.
- `harness/agent/graph.py` — `record_external_verdict`, the resume-after-park
  write site.
- `harness/agent/validators.py` — `RECEIPT_FIELDS` gains `reconciliation`,
  which is what lets `resolvable_paths` offer it and `plan` accept it.
- `harness/agent/plan.py` — `_EVIDENCE_PATH` admits `latest.reconciliation.*`
  (the regex is a second gate the plan's work items did not name), and the
  guidance gains a paragraph. The three shapes are true as written now, so
  nothing was deleted.
- `harness/memory/artifacts.py`, `harness/memory/answers.py`,
  `harness/ingest/adapters.py` — the three readers, all moved onto the shared
  helpers.

## The divergence the plan asked to resolve first

The plan recorded that the two runtimes write different receipts for the same
successful tool and asked which was intended before either changed. Neither
half of the premise survived contact with the code.

`execute_action` is the first-pass verification and the graph calls it itself
at `graph.py:935`; `record_external_verdict` is only reachable from
`load_pending_action` when the task is already
`waiting_for_external_condition`. They are two *moments*, not two
implementations, and both are live. `park_for_reconciliation` persists no
receipt — BUILD_SPEC_PHASE4 §5.1 writes one only together with reconciliation
evidence — so on resume the call's own payload was never durable and no longer
exists to drop. `output: null` there is the contract's direct consequence.

Accepted consequence, recorded rather than fixed: a criterion on a
parked-then-verified mutation can address `latest.ok` or
`latest.reconciliation.<field>`, never the call's own output. Making it
addressable means persisting the payload outside the receipt at park time,
which is a design change and not this one.

## Evidence passes the observation gate

Added on Peter's direction after the live replay (below) showed the same
calendar event stored twice in one receipt: redacted in the tool's payload,
intact in the evidence. `verify_action` returned the verify handler's raw
output, so evidence reached durable state neither secret-scrubbed nor capped.
It now goes through `observation.normalize`, the same last gate as any tool
observation.

Order is the contract, and it is the reason this is four lines rather than one:
**the verdict is computed from the raw answer, then the evidence is normalized
for storage.** Normalization can legitimately replace the body the verdict was
read from — `cap_output` turns a large answer into `{"preview": …}`, `_scrub`
can turn a hit into `{"redacted": true, …}` — and a credential in a provider's
transcript is not evidence about whether the effect happened. Verdicts are
therefore unchanged by this; only what is stored is.

Audit: `tool_tokens_redacted` carries `stage: "reconciliation"` to distinguish
it from a redacted tool result, and `reconciliation_resolved` gains
`evidence_redactions` and `evidence_truncated`.

## Deliberate asymmetry

A did-not-happen verdict still withholds the payload (`output: null`,
`error: "effect_not_observed"`, evidence present). The call's own success
claims the effect happened and the verifier could not observe it; carrying
both would let `latest.output.body.id` pass on an effect nobody saw. This
preserves the pre-change behavior of that branch exactly.

## Tests

`tests/CLAUDE.md` rates receipt reconciliation near-exhaustive and it had zero
coverage — no offline test executed an external tool at all, which is how the
guidance string and the envelope drifted apart unnoticed.

`tests/integration/test_reconciliation_flow.py` (9 tests, real gateway, real
egress policy, real store, provider faked at the transport): completed
verdict, did-not-happen verdict, pending, verifier unavailable, the graph's own
write site after a park, an AWS key echoed by the verifier reaching neither the
receipt nor an event payload, and the artifact projector across three receipt
generations. `tests/unit/test_receipts.py` covers the envelope's six keys and
the two-generation reader.

Four were confirmed red against the pre-change code: three by stashing the
implementation, and the scrub test by returning the raw verify output. The two
park tests pass either way, being new coverage of unchanged behavior rather
than regression tests.

Full offline suite: 457 passed, 6 live deselected. Ruff check and format clean.

## Out of scope, restated so it is not mistaken for fixed

`mcp_result` opacity is untouched. The bridges return it as a dict for some
tools and a JSON *string* for others, so `…mcp_result.<field>` still fails to
resolve for `create_event` under either shape. A create-event criterion stays
close to "the call returned `ok`". That is a third defect, living in the
bridges.

Conditional steps still have no vocabulary for "moot" — `task_91235450`'s
weather was bad, declining to create the event was correct, and there was no
way to say so. Untouched and not made worse.
