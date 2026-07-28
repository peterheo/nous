# Plan: reconciliation evidence stops moving the tool payload

Status: **implemented 2026-07-28, not yet deployed.** Directed by Peter
2026-07-28 after the `task_91235450` diagnosis, and re-ratified the same day
once the two approaches were compared side by side (§*Alternative considered
and rejected*). This is a plan, not a spec: no MUST/MUST NOT authority, no
stop-line amendments (`CLAUDE.md` → *Repository layout*).

Records: `DECISIONS.md` *"Reconciliation evidence is a sibling of the tool
payload, not a wrapper around it"*, the `BUILD_SPEC_PHASE5.md` §6.5 amendment
it names, and `build_history/phase4/{implementation,verification}/
RECEIPT_RECONCILIATION_ENVELOPE.md`. Two corrections to this plan came out of
the work and are recorded there rather than edited into the text below: the
§*Divergence* premise is wrong (both write sites are live, from the same
runtime, at different moments — see below), and the work items miss
`plan.py`'s `_EVIDENCE_PATH` regex, a second gate beside `RECEIPT_FIELDS`.

Prerequisite reading: `build_history/phase4/implementation/
CRITERION_NOT_YET_DECIDABLE_REPAIR.md` (commit `7e27eb9`), which fixed the
refusal message and left this underneath it.

## The defect

`harness/agent/plan.py` `_OBSERVATION_GUIDANCE` tells the planner:

> There are exactly three envelope shapes … Any tool whose ID begins with
> `mcp.` returns its payload under `mcp_result`:
> `latest.output.mcp_result.<field>`.

There is a fourth. `harness/agent/execution.py:347-372` rewraps the receipt of
any tool that is `receipt_class == "verifiable"` **and**
`side_effect_level == "external"` **and** `confirmation_policy == "always"`:

```python
output={"result": result.output, "reconciliation": reconciliation["evidence"]}
```

so the real path is `latest.output.result.mcp_result.<field>` — one level
deeper than any documented shape. Worse, `mcp_result` there is a JSON *string*,
so no `.<field>` suffix resolves at all.

Why it bites hard rather than occasionally:

- Per `CLAUDE.md` (Phases 9–12 §0.2 amendments inoperative), **every** external
  mutation currently holds `confirmation_policy: "always"`. The rewrap is the
  normal case for side-effecting tools, not an edge.
- `plan.py` `_SIDE_EFFECT_GUIDANCE` *requires* a deterministic or observational
  criterion on every step through the final side-effect step. So the planner is
  compelled to write an observational criterion for exactly the tool class
  whose envelope the guidance misdescribes.
- The model in `task_91235450` wrote `latest.output.mcp_result.id`. That is the
  path the guidance instructed. It was set up to fail.

## Divergence found while scoping — resolve this first

The two runtimes write **different receipts for the same successful tool**:

| Site | Success receipt `output` |
|---|---|
| `harness/agent/execution.py:368` | `{"result": <tool output>, "reconciliation": <evidence>}` |
| `harness/agent/graph.py:225` (`record_external_verdict`) | `{"reconciliation": <evidence>}` — tool output **dropped** |

`graph.py` uses the same branch for the completed and did-not-happen verdicts,
so on the graph path a successful external mutation loses its own payload
entirely. `CLAUDE.md` names LangGraph Stages 1–4 the live orchestration runtime,
which makes the graph shape the one production actually produces; the
`{"result", "reconciliation"}` receipts in `/data/harness.db` date from before
that cutover.

**Establish which is intended before changing either.** If the graph behavior is
a bug, that is a second fix and should be its own commit — do not fold it in
silently. If it is deliberate, say so in the DECISIONS.md entry, because it
means no criterion can ever address a side-effecting tool's own output.

**Resolved 2026-07-28: neither, because the premise is wrong.** These are not
two runtimes writing the same receipt. `execute_action` is the first-pass
verification and the graph calls it itself at `graph.py:935`;
`record_external_verdict` is reachable only from `load_pending_action` once the
task is already `waiting_for_external_condition`. Both shapes are live, from
the same runtime, at different moments — the `{"result", "reconciliation"}`
receipts in `/data/harness.db` are not pre-cutover relics.
`park_for_reconciliation` persists no receipt (§5.1 forbids one without
evidence), so on resume the payload was never durable and no longer exists to
drop. The conclusion above still holds for the parked path only, and is
accepted rather than fixed.

## The change (ratified)

Make `reconciliation` a **sixth top-level receipt field** rather than a wrapper
inside `output`:

```python
{"ok": ..., "output": <tool output, untouched>, "error": ...,
 "tool_id": ..., "truncated": ..., "reconciliation": <evidence>}
```

Why this and not something else:

- **An evidence path stops depending on tool policy.** This is the decisive
  reason, and it is about drift rather than about today. Phases 9–12 exist in
  large part to move ratified mutations off `confirmation_policy: "always"`.
  Under the current shape, the day that flips for a tool its receipt silently
  reshapes and every criterion written against it breaks — while the guidance
  becomes wrong in the opposite direction. With `output` holding the tool's own
  payload unconditionally, a policy change is invisible to evidence paths.
- `output` keeps the tool's own payload at its documented depth, so
  `latest.output.mcp_result.<field>` becomes true again and the guidance's
  "exactly three envelope shapes" stops being a lie. No fourth shape to teach.
- Reconciliation evidence stays addressable, at `latest.reconciliation.*`.
- It does not touch the transaction contract. `BUILD_SPEC_PHASE4.md` §5.1
  *Verifiable completion* requires that "the action's receipt is written only
  together with reconciliation evidence … ONE transaction." That mandates
  **atomicity, not JSON nesting** — co-writing a sibling key in the same
  `complete_action` call satisfies it verbatim. Confirm this reading holds
  before proceeding; it is the hinge of the whole plan.

## Alternative considered and rejected

**Teach the planner the fourth shape.** Add to `_OBSERVATION_GUIDANCE`: when a
tool's catalog entry shows `receipt_class: verifiable` **and**
`side_effect_level: external` **and** `confirmation_policy: always`, its payload
nests one level deeper under `result`. One string edit and one eval case; no
code change, no spec amendment, no backward-compatibility surface.

This is genuinely writeable — `registry.capability_catalog` (`registry.py:230`)
already exposes all three fields to the planner, so the model has the
information the rule needs. Rejected anyway, for two reasons:

1. It makes writing an evidence path a three-field conditional, asked of the
   component that has now produced this same envelope-shape defect twice in the
   series (5th, 2026-07-27; 8th, 2026-07-28). Adding a branch to a rule the
   model already gets wrong unconditionally is not obviously an improvement.
2. It does not survive the policy drift described above.

Recorded so it is not re-litigated cold. Note the two do not conflict: if the
live bug needs closing before this lands, the guidance edit is a legitimate
stopgap that gets deleted when the change below ships.

**Calibration, so this plan is not oversold:** for `task_91235450` itself both
approaches work equally well. The advantage here is structural, not local.

## Work items

1. **Governance first.** `docs/specs/BUILD_SPEC_PHASE5.md` (§"Deferred —
   ID-based verification") establishes that touching the receipt schema needs
   "a `DECISIONS.md` entry naming the first server that needs it, plus an
   amendment to this section — not a new phase." Follow the M17 pattern (see
   DECISIONS.md 2026-07-24, Phase 8 waiver, for the entry shape): the
   DECISIONS.md entry *is* the recorded governance change, and it names the
   spec amendment explicitly.
2. `harness/agent/validators.py` — `RECEIPT_FIELDS` gains `"reconciliation"`.
   This is load-bearing in two directions: `resolvable_paths` will not offer a
   path outside it, and `plan.py` validates written evidence against the same
   set.
3. Both write sites, consistently: `harness/agent/execution.py:364-378` and
   `harness/agent/graph.py:210-230`.
4. `harness/memory/artifacts.py:78-91` — the projector walks
   `result` → `mcp_result` → `event`, with a nested `reconciliation` fallback.
   It must read **both** shapes: stored receipts in `/data/harness.db` keep the
   old one forever. This is inside the artifact-memory hard rule
   (`CLAUDE.md` → *Hard rules*): the projector stays deterministic and closed,
   and the `{None, "calendar_event"}` allowlist must not widen as a side effect.
5. `harness/agent/plan.py` `_OBSERVATION_GUIDANCE` — the three shapes are now
   true as written. Add addressing for `latest.reconciliation.*` and delete
   nothing else; the list-index and "one path per criterion" text stays.
6. `tests/unit/CLAUDE.md` invariant 10 currently reads "the envelope's **five**
   keys are always present." Update it, or the invariant list and the code
   disagree — exactly the drift `tests/CLAUDE.md` says to resolve before
   committing.

## Test bar

`tests/CLAUDE.md` lists **receipt reconciliation** among the six paths where
100% branch coverage is justified, and rates it "near exhaustive" alongside the
gateway and confirmation. Budget accordingly — this is not a one-test change.

Cover at minimum: completed verdict, did-not-happen verdict, pending/park,
verify-handler unavailable, and the same matrix on both runtimes until the
divergence above is resolved. Plus an old-shape receipt read by the artifact
projector, which is the backward-compatibility guarantee.

## Before deploying

The full pre-deployment bar in `tests/CLAUDE.md` applies, and two items are
load-bearing here rather than ceremonial:

- **A migration test against a copy of live data.** Stored receipts do not
  change shape; the readers do.
- The replay method that has paid off repeatedly:
  `docker cp nous:/data/harness.db …`, then run the new readers against the real
  committed receipts. It distinguishes "my change broke it" from "my change
  exposed it."

Then `sh deploy/check-nous.sh`, a `build_history/phase4/verification/` record,
and a `PROGRESS.md` paragraph.

## Explicitly out of scope

**`mcp_result` opacity — this change does not fix it, and must not be described
as if it does.** The MCP bridges return `mcp_result` as a dict for some tools
(`list_events`) and as a JSON *string* for others (`get_event`,
`create_event`), depending on whether the server answered with structured
content or a text block. Under the current shape *and* under the change above,
`latest.output[.result].mcp_result` resolves to that string, passes as
non-null, and cannot be addressed into — so `…mcp_result.id` fails either way.

The practical consequence is worth stating plainly: a create-event criterion
stays close to "the call returned `ok`" whichever shape wins. That is a third
defect, orthogonal to this one, living in the bridges rather than the receipt
envelope. It is the reason `task_91235450`'s criterion was doomed even with a
correct prefix.

**Conditional steps have no vocabulary for "moot."** A step whose criterion
asserts an effect contingent on a runtime finding is unsatisfiable when the
condition is false — `task_91235450`'s weather was bad, the model was right not
to create the event, and there was no way to say so. This plan does not address
it and does not make it worse. It needs its own decision about whether
`skip` is legal for a step whose guard failed.
