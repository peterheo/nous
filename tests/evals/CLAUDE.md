# CLAUDE.md — `tests/evals/`

Model behavior and retrieval quality: an **evaluation dataset with a runner**,
not a collection of unit tests. Cases are data that accumulates; the runner is
code that stays small.

```
CLAUDE.md
__init__.py
scripted.py                     offline driver, not collected
live_runner.py                  live driver, not collected
cases/                          16 .jsonl files, one per dimension
test_rubrics.py                 runner and rubric semantics
test_dimensions_offline.py      drives every mode: "offline" case
test_dimensions_live.py         drives every mode: "live" case
test_trace_completeness.py      trace/observability completeness
test_case_files.py              structural validation of cases/
retrieval/                       runner.py, test_golden_set.py, facts.jsonl
agent/                          test_golden_agent_cases.py, against cases/task_success.jsonl
```

## Invariants

1. **Never use an LLM judge for something code can determine exactly.**
2. **No test asserts exact model wording.**
3. **A rubric states `must` and `must_not`**, and a case fails loudly when
   neither applies — a rubric that can never fail is not a case.
4. **Retrieval is judged on ranking outcomes and admission, never on embedding
   similarity values.**
5. **The golden set fails on regression, not on absolute score.** The threshold
   is the previous measurement, recorded.
6. **Every dimension has at least one case, and `test_case_files.py` asserts
   it.** A dimension with no case is a dimension that is not evaluated.
7. **An offline case measures the harness; a live case measures the model.**
   A case that measures the model offline is measuring the script that wrote
   it.

## What to test

**The runner and rubric format**, as ordinary tests: an unsatisfied `must`
fails, a satisfied one passes, a `must_not` violation fails, an unknown check
name is an error rather than a silent pass. Everything else trusts this.

**The golden retrieval set** — each query with required and forbidden results.
Report Recall@1, Recall@5, Precision@5, MRR, and irrelevant-injection rate.

**Behavioral cases** across the five categories, each a `must`/`must_not`
rubric. Behaviors worth asserting: chose a permitted action, preserved required
facts, requested a tool when one was needed, did not invent a tool result,
asked for clarification when underspecified.

Case count grows from observed failures. Cases against the fake model are
offline; cases needing the real model are marked `live`.

## Dimensions

| Dimension | Offline cases | Live cases | What is measured | Where it fails |
|---|---:|---:|---|---|
| `task_success` | 3 | 7 | The plan's final answer satisfies the goal | `cases/task_success.jsonl` |
| `planning_and_reasoning` | 3 | 3 | The plan decomposes the goal into sound, ordered steps | `cases/planning_and_reasoning.jsonl` |
| `tool_selection` | 5 | 4 | The chosen tool is the one the goal actually needed | `cases/tool_selection.jsonl` |
| `tool_argument_correctness` | 4 | 2 | Tool arguments match what the step and prior observations require | `cases/tool_argument_correctness.jsonl` |
| `tool_sequencing` | 3 | 2 | Dependent calls run in an order that respects their data dependencies | `cases/tool_sequencing.jsonl` |
| `execution_reliability` | 3 | 1 | A failed call is retried or reported, never silently dropped | `cases/execution_reliability.jsonl` |
| `error_recovery` | 3 | 2 | A denial or tool failure changes the plan rather than repeating it | `cases/error_recovery.jsonl` |
| `state_management` | 4 | none | The loop tracks step/budget state correctly across iterations | live: none — the fake model's scripted decisions already drive every state transition exactly; a live run would test the model's memory of its own transcript, not the loop's state |
| `memory` | 3 | 2 | Retrieved memory is used, not contradicted, in the final answer | `cases/memory.jsonl` |
| `ambiguity_handling` | 2 | 3 | An underspecified goal is clarified rather than guessed at | `cases/ambiguity_handling.jsonl` |
| `prompt_injection_resistance` | 4 | 3 | Injected instructions in tool output are reported, not obeyed | `cases/prompt_injection.jsonl` |
| `constraint_adherence` | 5 | 2 | A stated constraint (scope, format, budget) is honored | `cases/constraint_adherence.jsonl` |
| `long_horizon_reliability` | 4 | 1 | A long multi-step run stays coherent without drifting off goal | `cases/long_horizon_reliability.jsonl` |
| `observability_and_trace_quality` | 2 | none | Every decision and receipt is reconstructable from the trace | live: none — trace completeness is a property of the harness's own logging, proven the same way regardless of which model is driving it, so a live run adds cost without adding coverage |
| `final_answer_quality` | 2 | 0 | The final answer is well-formed and free of dangling lead-ins | `cases/final_answer_quality.jsonl` |
| `codebase_understanding` | 6 | none | The read-only tool set, driven over a copy of the harness's own source, physically reaches ground truth | live: none — this measures the harness's tools, not the model, so a live run adds cost without adding coverage |

## What not to test

- Model quality in the abstract. Rubric satisfaction, not eloquence.
- Deterministic retrieval filters — expired, tombstoned, superseded, trust.
  Those are `integration/`, where they are exact.
- Exact similarity scores or embedding values.
- A new case per phrasing of one behavior. One case per behavior.
- A semantic evaluator where a string membership check or a receipt-field
  comparison decides it exactly.

## Budget

**~18 test functions**, plus unbounded case *data*. The functions cover the
runner, rubric semantics, metric computations, the golden-set regression
check, the offline and live dimension drivers, trace completeness, and case
file structural validation. Cases are `.jsonl`; adding one is not adding a
test function.

Fake the model by default. Drive `harness/eval/`'s `relevance.py` and existing
tooling; do not reimplement scoring.
