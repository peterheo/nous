# Agent-step efficiency investigation — delivery specification

Status: **implemented and verified, 2026-08-01.** This document breaks
`AGENT_STEP_EFFICIENCY_INVESTIGATION.md` into bounded deliverables. The owning
specification and final review used GPT-5.6 Sol; the bounded mechanical
implementation ran in a fresh GPT-5.6 Luna worker at xhigh. It is a plan under
`docs/plans/`, not a normative build spec: it grants no MUST/MUST NOT authority
and amends no stop line (`CLAUDE.md` → *Repository layout*).

The implementation applies the classifiers and report contracts below without
making architectural or behavioral choices.

## Outcome

Produce a reproducible, read-only report that answers every question the
existing corpus can answer, names what the corpus cannot establish, and
recommends either a bounded next change or stopping the effort.

There are two independent deliverables:

1. correct the confirmed HTTP-receipt example in the planner guidance; and
2. add and run the read-only corpus analyzer.

The likely follow-on change — enriching a resolved-`null`/`false` refusal
detail — is not part of this implementation. It affects model context and can
render tool-returned data, so it needs its own Sol-owned security specification
after the report establishes that it is worth doing.

## Fixed boundaries

- Production task behavior and database contents remain unchanged by the
  analysis.
- Database reads go through `harness/store/`; the analyzer contains no SQL,
  opens no SQLite connection directly, and does not add a migration.
- The report emits aggregates and opaque task/plan identifiers only. It never
  emits goals, results, tool arguments, receipt values, criterion text,
  memory identifiers, or credentials.
- A resolved failed value is reported only as `null` or `false`. No value is
  stringified.
- Existing criterion evaluation, budgets, confirmation, grants, schedules,
  transactions, and tool policy remain unchanged.
- Default tests use a temporary database and the fake LLM; live endpoints are
  not called.
- The live 3–5-run weather comparison remains a separate operator ceremony.
  It is not silently replaced by an offline test or a single new sample.

## E1 — correct the confirmed HTTP guidance defect

### Change

Edit `harness/agent/plan.py::_OBSERVATION_GUIDANCE` so the HTTP envelope is
described as two siblings:

- transport status: `latest.output.status_code`
- parsed response payload: `latest.output.body.<field>`

The guidance may use `latest.output.body.results` as its payload example. It
must not imply `latest.output.body.status_code`.

### Acceptance

One existing planner-prompt test module proves all three facts:

- the instruction contains `latest.output.status_code`;
- it contains `latest.output.body.<field>` or an unambiguous equivalent plus a
  concrete body-field example; and
- it does not contain `latest.output.body.status_code`.

No receipt code, validator, or runtime branch changes in E1.

## E2 — checked-in corpus analyzer

### Location and CLI

Add:

`build_history/phase5/analysis/agent_step_efficiency.py`

Command:

```sh
python build_history/phase5/analysis/agent_step_efficiency.py \
  --database /data/harness.db \
  --format markdown
```

Supported formats are `markdown` and `json`. `--minimum-events` defaults to
`5`; `--minimum-stratum-size` defaults to `5`. The database path is validated
as an existing file before constructing `Database`, so a typo cannot create an
empty database during a supposedly read-only run.

For identical store contents and options, output is byte-stable. The report
uses the greatest event timestamp as its corpus watermark instead of the
current clock.

### Corpus model

Load only through these public store APIs:

- `tasks.list_all`
- `tasks.list_actions`
- `tasks.list_plans`
- `tasks.get_steps`
- `events.list_events`

Group task-scoped events by `task_id` in `event_seq` order. A task enters the
latency comparison when it carries at least `--minimum-events` task-scoped
events. Its span is the difference between its first and last event timestamps.

The stall signals are:

- `decision_refused`
- `loop_detected`
- `invalid_decision_output`

`budget_exhausted` is reported separately and is not folded into the stall
definition.

### Goal-shape classifier

Classification is deterministic and ordered. Calendar tool evidence wins over
goal keywords. The specific weather-keyword class precedes generic web tool
evidence so weather runs stay in one stratum after they call `web_search` or
`web_fetch`.

1. `calendar_write`: an action uses `mcp.gcal.create_event`,
   `mcp.gcal.update_event`, or `mcp.gcal.delete_event`.
2. `schedule_read`: an action uses `mcp.gcal.list_events` or
   `mcp.gcal.get_event`, with no calendar-write action.
3. `weather_lookup`: the normalized goal contains `weather`, `forecast`,
   `temperature`, `rain`, `snow`, or `storm`, with neither calendar class
   above.
4. `web_research`: an action uses `web_search`, `web_fetch`, an
   `mcp.exa.*` tool, or an `mcp.firecrawl.*` tool.
5. `status_check`: the origin begins with `schedule:` or an action uses an
   `mcp.nous-status.*` tool.
6. `other`: everything else.

The report contains counts for every class so classifier coverage is visible.
It never prints the goal that caused a keyword match.

### Q1 — recoverable latency

For each goal shape, split eligible tasks into `stalled` and `clean`. Report
`n` for both groups. A median and stalled-minus-clean gap are emitted only
when both groups independently meet `--minimum-stratum-size`; otherwise the
cells contain `insufficient_sample`.

The report may conclude that the within-stratum gap survives only when at
least one stratum is eligible. It may not extrapolate an eligible stratum to
the other classes.

### Q2 — repeated refusal pairs

For every `loop_detected` event whose reason is
`repeated_completion_refusal`, find the two preceding
`decision_refused/completion_criteria_failed` events for the same task and
step.

Classify each pair:

- `bare`: every failure detail in both refusals is exactly
  `"observational evidence"`;
- `rich`: neither refusal contains that bare detail;
- `mixed`: anything between those cases;
- `unpaired`: two matching predecessors are unavailable.

Also report whether the two refusal payloads are identical.

The raw structured decision is not persisted. The report therefore sets
`decision_change_observable` to `false` and explicitly says the corpus cannot
show changes to claimed criteria or other decision fields. The fake LLM may
prove deterministic handling and message shape, but it is not evidence that a
real model changes its mind.

### Q3 — resolved `null` versus `false`

For each bare observational failure:

1. map `step_id` to its immutable plan step;
2. map the recorded criterion text back to exactly one observational criterion
   on that step;
3. collect receipts written no later than the refusal event from steps in the
   same lineage, where lineage is the existing description plus unordered tool
   set identity;
4. resolve the criterion using the validator's newest-receipt-first semantics;
   and
5. count only the state: `null`, `false`, `absent`, `no_receipt`,
   `ambiguous_criterion`, or `unexpected_passing_value`.

The report never emits the value, criterion text, receipt, or goal. Counts are
split by goal shape and evidence-path family:

- `receipt_root` (`latest.ok`, `latest.error`, and other top-level fields)
- `http_status`
- `http_body`
- `mcp_result`
- `reconciliation`
- `other`

This reconstruction is an inference from immutable plan/action history and
timestamps, so the report labels it as such.

### Q4 — productive work versus recovery

Individual successful decision payloads are not audited, but one agent
iteration has a durable retrieval boundary. Segment each task at
`memory_retrieval_completed` or agent-scoped `degraded_retrieval` events after
the first `plan_committed` event. Reconcile the segment count with the task's
persisted `spent.steps`; report any difference rather than hiding it.

An observational criterion on a completed step identifies the newest eligible
receipt that satisfies it. An action is `cited` when it supplies at least one
such criterion. Classify each observable iteration, in this priority order:

1. `recovery`: contains `decision_refused`, `invalid_decision_output`,
   `action_denied`, `loop_detected`, `completion_without_tool_call`, or
   `plan_revised`;
2. `productive_dispatch`: dispatches at least one action later identified as
   cited;
3. `uncited_dispatch`: dispatches actions but none is later identified as
   cited;
4. `step_progress`: contains a `checkpoint_written` event with reason
   `step_completed`, or a transition to `completed`;
5. `other`.

These are observable outcome classes, not a claim about the model's private
reasoning. Report both counts and percentages, plus unsegmented persisted
steps.

### Q5 — revision integrity

Semantic equivalence cannot be decided safely by a string heuristic. The
analyzer instead produces a conservative candidate census for adjacent plan
versions:

- `objective_criterion_removed`
- `observational_to_asserted`
- `evidence_weakened_to_latest_ok`
- `evidence_path_shortened`
- `step_removed_or_repurposed`
- `no_structural_weakening_found`

Steps are paired only by the existing lineage identity. Unpaired steps are
`step_removed_or_repurposed`, not automatically called hollowed out. The
report includes opaque task ID and plan-version pairs for candidates requiring
manual review, but no step description or criterion text.

### Q6 — failures without the three stall signals

For failed tasks carrying none of the three stall signals, count the last
material audit marker before the terminal `task_transition`:

- `budget_exhausted`
- `action_denied`
- `plan_rejected`
- `completion_without_tool_call`
- `tool_or_ingest_failure`
- `reconciliation_or_recovery`
- `no_recorded_cause`

Also report `task.result is present` as a boolean count, never the result text.
This is a failure-signature census, not a causal claim.

## E3 — tests and live report

Add focused deterministic tests for these invariants:

1. output never contains seeded private goal, result, argument, receipt, or
   criterion values;
2. the stratum threshold suppresses underpowered medians;
3. repeated-refusal pairs distinguish bare, rich, mixed, and unpaired;
4. receipt-at-refusal reconstruction distinguishes `null`, `false`, and absent
   without rendering a value;
5. one cited dispatch, one refusal/revision segment, and one uncited dispatch
   enter different outcome classes;
6. an observational criterion weakened to `latest.ok` is flagged, while an
   unchanged criterion is not;
7. a missing database path fails without creating a file; and
8. JSON and Markdown render deterministically.

Run the analyzer against the live corpus through the deployed store boundary
and check in:

`build_history/phase5/analysis/AGENT_STEP_EFFICIENCY_2026-08-01.md`

The report ends with one of three recommendations:

- `stop`: no eligible within-stratum latency gap;
- `evaluate`: evidence is underpowered or model-response causation remains the
  only missing link; or
- `specify_falsy_detail`: an eligible gap survives and bare resolved-value
  refusals materially dominate repeated completion refusals.

The recommendation rule is mechanical:

1. no eligible stratum → `evaluate`;
2. eligible strata exist but none has a positive stalled-minus-clean gap →
   `stop`;
3. otherwise use `specify_falsy_detail` only when reconstructed `null` plus
   `false` failures exceed the number of paired repeated-completion loops,
   total at least two, and bare pairs are at least as numerous as rich pairs;
4. every other result → `evaluate`.

`specify_falsy_detail` authorizes only a new specification, not the behavior
change itself.

## Verification command

```sh
.venv/bin/pytest -q \
  build_history/phase5/analysis/test_agent_step_efficiency.py \
  tests/integration/test_agent_flow.py
.venv/bin/ruff check \
  build_history/phase5/analysis/agent_step_efficiency.py \
  build_history/phase5/analysis/test_agent_step_efficiency.py \
  tests/integration/test_agent_flow.py \
  harness/agent/plan.py
.venv/bin/ruff format --check \
  build_history/phase5/analysis/agent_step_efficiency.py \
  build_history/phase5/analysis/test_agent_step_efficiency.py \
  tests/integration/test_agent_flow.py \
  harness/agent/plan.py
```

No full-suite, deployment, live weather run, behavior change, or database
write is bundled into this delivery.
