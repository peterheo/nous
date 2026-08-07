# Plan: why a four-step task sometimes takes seven

Status: **offline investigation complete, 2026-08-01; recommendation:
`evaluate`.** The delivery contract is
`AGENT_STEP_EFFICIENCY_WORK_SPEC.md`; the reproducible live-corpus result is
`build_history/phase5/analysis/AGENT_STEP_EFFICIENCY_2026-08-01.md`. The
confirmed HTTP-guidance defect was corrected independently, deployed 2026-08-01
17:07Z, and checked by the five-run ceremony in
`build_history/phase5/verification/E1_WEATHER_CEREMONY_2026-08-01.md`: the
defect does not recur, and the one stalled run failed instead on
`observation_field_true` against a resolvable non-boolean path. No
resolved-falsy-detail behavior change is authorized or claimed. This remains a
plan, not a normative spec: no MUST/MUST NOT authority and no stop-line
amendments (`CLAUDE.md` → *Repository layout*).

Prerequisite reading: `build_history/phase5/verification/
LATENCY_INVESTIGATION_2026-08-01.md` and its MTP companion in the same
directory (what was already fixed, and why the remaining cost is not decode);
`docs/plans/RECEIPT_RECONCILIATION_ENVELOPE.md` (the closest prior work — same
family of defect, different surface).

## Why now

The latency work is done and the cheap wins are spent. Decode is 1.41× faster
with MTP, and read-only confirmations no longer block. Against the one prompt
with real history — "Hi Nous, what's the weather for tomorrow?", run five
times — that bought less than expected:

| when | wall clock | steps | tools | revisions |
| --- | ---: | ---: | ---: | ---: |
| 07-27 01:09 | 327.0s | 18 | 8 | 3 |
| 07-27 12:56 | 87.9s | 5 | 1 | 0 |
| 07-27 13:29 | **38.5s** | 4 | 1 | 0 |
| 07-28 14:31 | 142.5s | 6 | 3 | 0 |
| 08-01 03:55 | 79.8s | 7 | 2 | 1 |

The fastest run of that prompt predates every optimization. What separates 38.5s
from 327s is not tokens per second — it is how many steps the agent takes and
whether it stalls. That is now the dominant term, and it is unmeasured.

**Size of the prize, with a caveat.** Across 133 tasks carrying ≥5 events:

| | n | median span |
| --- | ---: | ---: |
| no refusal, loop, or invalid output | 69 | **44.0s** |
| at least one of them | 64 | **126.0s** |

The caveat is load-bearing: this is correlation, and the obvious confound is
that harder goals both take longer *and* stall more. Establishing how much of
the 82s gap is recoverable is the first question below, not an assumption of
this plan. Medians are used deliberately — the clean group's mean is 917s,
dragged by a handful of long scrape tasks that never stumbled.

## What the events already say

Census over the full `events` table (136 tasks with events):

```text
decision_refused           144      touching  54 tasks (40%)
loop_detected               65      touching  32 tasks (24%)
invalid_decision_output     22      touching  11 tasks ( 8%)
plan_revised                72
budget_exhausted            19
```

`decision_refused` splits 97 `completion_criteria_failed`, 24
`unfinished_steps`, 23 `step_not_active`. `loop_detected` splits 41
`repeated_completion_refusal`, 18 `identical_observation`, 6 unlabeled.

**Stalling is not only a latency problem — it tracks outright failure.** Of 136
tasks: 75 completed, 45 failed, 13 cancelled, 3 expired. Among the 45 failures,
19 carry `budget_exhausted`, 18 `decision_refused`, 17 `loop_detected`, and 17
carry none of the three. Turned around: 27 tasks have hit `loop_detected` and
reached a terminal state, and **17 of them (63%) failed**, against a 33% base
rate across all tasks. A stalled task is roughly twice as likely to die as an
ordinary one.

That reframes the goal. This investigation was opened over 80 seconds of
latency, but the same mechanism is implicated in a third of all task deaths,
which is the more valuable thing to fix. It also connects directly to the
running diagnosis log of task deaths, whose two recurring classes are
receipt-envelope evidence paths and recovery messages that do not name the
legal alternative — both of them refusal-detail problems.

### Finding 1 — the good diagnostic covers a fifth of the cases

Of 111 individual criterion failures inside `completion_criteria_failed`:

- **21 (19%)** carry the rich unresolved-path detail from
  `harness/agent/execution.py:220-270` — it names the paths that *do* resolve,
  distinguishes "not yet decidable" from "unsatisfiable", and is phrased as a
  finding rather than an order. All three properties were bought with real
  incidents (`task_e3d5d58e`, `task_91235450`, `task_fab3ee26`) and the
  docstrings record why.
- **90 (81%)** carry the detail string `"observational evidence"` and nothing
  else — from `harness/agent/validators.py:318` and `:336`, where the path
  *resolved* but the value was `None` or `False`.

That asymmetry is the central observation of this plan. The expensive,
hard-won diagnostic fires on the minority case. The majority case tells the
model only that an observational criterion failed — not what value was found,
not whether it was `null` versus `false`, not which of the step's criteria is
closest to satisfiable. A model that cannot tell those apart has no better move
than to try again, which is precisely the `repeated_completion_refusal` →
`loop_detected` → `plan_revised` sequence that accounts for 41 of 65 loops.

**This is a hypothesis about causation, not a measured fact.** It is question 2
below.

### Finding 2 — one confirmed defect, already reproducible

Today's run (`task_9839a9df`) lost ~18 of its 80 seconds to this cycle:

```text
03:55:33.617  memory_retrieval_completed
03:55:36.580  decision_refused   latest.output.body.status_code does not resolve
03:55:41.243  decision_refused   (identical)
03:55:41.247  loop_detected      repeated_completion_refusal
03:55:51.323  plan_revised       version 2
```

The planner wrote `latest.output.body.status_code`; the real path is
`latest.output.status_code`. `_OBSERVATION_GUIDANCE` in
`harness/agent/plan.py:52` invites exactly that error:

> Tools that call an HTTP endpoint … **return only status_code and body**, so
> the payload is one level deeper under body: `latest.output.body.<field>`

`status_code` is a sibling of `body`, not a field inside it — but the sentence
names `status_code` and `body` together and then says `<field>` goes under
`body`. Substituting `<field>` = `status_code` produces the wrong path directly
from the guidance. This has fired 3 times in the recorded history; the other
unresolvable paths are `latest.output.mcp_result.id` (6),
`latest.output.body.results` (4), `latest.output.mcp_result.events` (4),
`latest.output.mcp_result.text` (3), and two singletons.

This one is small, confirmed, and cheap. It is deliberately **not** the point
of this plan — it is the worked example proving the method finds real defects,
and it should be fixed on its own rather than waiting for the investigation.

## Questions

1. **How much of the 82s median gap is recoverable?** Stratify tasks by goal
   shape (weather lookup, calendar write, schedule read, web research) and
   compare stalling and non-stalling runs *within* each stratum. If the gap
   survives stratification, it is process cost; if it collapses, it was task
   difficulty and this plan should stop here.
2. **Does an uninformative refusal detail cause the repeat?** For each
   `repeated_completion_refusal`, check whether the two refusals carried the
   bare `"observational evidence"` detail or the rich one, and whether the
   model changed its decision between them. If rich details are followed by a
   changed decision and bare ones by an identical decision, the mechanism is
   established.
3. **Which criteria fail on a resolved-but-falsy value, and why?** Capture the
   resolved value at refusal time (it is not currently recorded). Distinguish
   a criterion that is wrong from a tool that genuinely returned nothing.
4. **Are the extra steps spent on work, or on recovery?** Classify each step as
   productive (issued a tool call whose receipt was later cited) or overhead
   (refusal, revision, re-plan). Today's run is 2 productive tool calls in 7
   steps; a census would say whether that ratio is typical.
5. **Do plan revisions recover the goal or hollow it out?** `task_91235450` and
   `task_fab3ee26` both revised toward weaker criteria. 72 revisions are
   recorded; how many ended with a criterion that still checks what the step
   existed to check?
6. **Why do 17 failed tasks carry none of the three stall signals?** They are
   38% of all failures and are invisible to every metric in this document.
   Until they are classified, the stall hypothesis cannot claim to explain task
   death generally — only the half of it that is instrumented.

## Method

Read-only throughout. No harness change is authorized by this plan, and no
production behavior may be altered to gather data.

1. **Extend the census.** The scripts used for the numbers above are ad-hoc;
   promote them to a checked-in analysis under `build_history/phase5/analysis/`
   so the numbers are reproducible as the corpus grows. All access through
   `harness/store/` — no raw SQL (`CLAUDE.md` → *Hard rules*).
2. **Stratify by goal shape** for question 1. The corpus is small (136 tasks,
   ~75 completed), so report counts alongside every median and refuse to draw
   conclusions from strata below n=5.
3. **Pair the refusals** for question 2 — this needs the decision payloads, not
   just the refusal events, to tell "changed its mind" from "repeated itself".
4. **Reproduce against the fake LLM.** Anything proposed as a fix gets a
   failing test in `tests/agent/` first, driven by `llm/fake.py` and a temp DB
   (`CLAUDE.md` → *Hard rules*). The weather trace above is a ready-made
   fixture: an HTTP-tool receipt plus a criterion citing
   `latest.output.body.status_code`.
5. **Re-run the weather prompt 3–5 times** before and after any change. The
   single post-MTP sample is not a baseline, and that is the honest limit on
   every latency claim made so far.

## What would have to be true to act

The four questions from `CLAUDE.md` → *Workflow*, answered in advance for the
change this investigation is most likely to propose — enriching the
resolved-but-falsy refusal detail:

1. **What new thing can the system do?** Nothing. The model is told *why* an
   observational criterion failed, in the same place it is already told why an
   unresolved path failed.
2. **What must never happen because of it?** The detail must never become an
   instruction. `execution.py:262-266` records that an imperative in this field
   became a standing order the model re-executed until the budget died
   (`task_fab3ee26`) — it is an event, so it stays in `recent_observations` and
   is re-read every iteration. It must never leak a secret value: refusal
   details flow into model context, so any resolved value rendered into one
   goes through the secrets detector first, and events record only the pattern
   name (`CLAUDE.md` → *Hard rules*). It must never widen what a criterion
   accepts — a clearer message must not become a weaker check.
3. **Which tests prove those boundaries?** A test that a rendered value
   containing a credential-shaped token is redacted before reaching the detail;
   a test that the detail is phrased as a finding, asserted against the same
   corpus of imperatives the existing message avoids; a test that criterion
   evaluation is byte-identical before and after, so only the message changed.
4. **How does it recover when it fails halfway?** It cannot fail halfway — the
   detail is computed inside an already-failing validation path and written as
   part of the existing `decision_refused` event. No new transaction, and none
   of the three §5.1 contracts is touched.

## Explicitly out of scope

- Any change to how criteria are *evaluated*. This is about what the model is
  told when one fails, not about what passes.
- Any relaxation of budgets (`max_steps`, `max_plan_revisions`,
  `max_consecutive_failures`). Raising a cap hides the cost rather than
  removing it, and the caps are the only thing bounding a stalled task.
- Further model-server tuning. `--cache-reuse N` remains unexplored, but the
  measurements above say the remaining time is not in the model.
- Anything touching Phase 9 grants or confirmation policy. External mutations
  keep `confirmation_policy: "always"` (`CLAUDE.md` → *Hard rules*), and
  nothing in this investigation bears on that.

## Known limits of the evidence

- **n=1 after the MTP change.** Every "after" number in this document rests on
  a single weather run that happened to stall. It may be unrepresentative in
  either direction.
- **The corpus is small and self-selected.** 136 tasks, many of them
  deliberate probes from earlier debugging sessions rather than ordinary use.
  The scheduled `status-check` fires (23–27s, 3 steps, no stalls) are a large
  and unrepresentative share of the clean group.
- **Refusal details are not currently recorded with the resolved value**, so
  question 3 cannot be answered from the existing corpus at all — it needs
  either new instrumentation or replay against the fake LLM.
- **Failure is recorded as a transition, not an event type.** There is no
  `task_failed` event; `task_transition` to `failed` is the record. Any census
  counting event types will silently miss all 45 failed tasks.
