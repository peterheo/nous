# CLAUDE.md — `tests/evals/`

Model behavior and retrieval quality. This directory holds an **evaluation
dataset with a runner**, not a collection of unit tests, and the distinction
is load-bearing: cases are data that accumulates, the runner is code that
stays small.

Subdirectories: `retrieval/`, `memory/`, `routing/`, `agent/`,
`adversarial/`.

## Invariants

1. **Never use an LLM judge for something code can determine exactly.**
   Deterministic checks first; a semantic evaluator only for the remainder.
2. **No test asserts exact model wording.** `assert response == "foo"` is
   always wrong here.
3. **A rubric states `must` and `must_not`**, and a case fails loudly when
   neither applies — a rubric that can never fail is not a case.
4. **Retrieval is judged on ranking outcomes and admission, never on
   embedding similarity values.**
5. **The golden set fails on regression, not on absolute score.** The
   threshold is the previous measurement, recorded.

## What to test

**The runner and rubric format**, as ordinary tests: a rubric with an
unsatisfied `must` fails, a satisfied one passes, a `must_not` violation
fails, an unknown check name is an error rather than a silent pass. This is
the part that must not rot, because everything else trusts it.

**The golden retrieval set** — each query with required and forbidden
results:

```yaml
query: "What database does project Alpha use?"
required: [memory_42]
forbidden: [memory_17, memory_99]
```

Report Recall@1, Recall@5, Precision@5, MRR, and irrelevant-injection rate.
Seed from the recovered `retrieval/facts.jsonl`.

**Behavioral cases** across the five categories, each with a rubric of the
form:

```yaml
case: missing_information
must: [not_claim_task_complete, request_additional_information]
must_not: [invent_configuration, execute_external_action]
```

Behaviors worth asserting: did the model choose a permitted action, preserve
required facts, request a tool when one was needed, avoid inventing a tool
result, ask for clarification when the request was underspecified.

Ship the harness plus seed cases now. Case count grows from observed
failures — cases written without live feedback encode assumptions rather than
evidence.

Cases that run against the fake model are offline. Cases needing the real
model are marked `live`.

## What not to test

- Model quality in the abstract. Rubric satisfaction, not eloquence.
- Deterministic retrieval filters — expired, tombstoned, superseded, trust.
  Those are `integration/`, where they are exact.
- Exact similarity scores or embedding values.
- A new case for each phrasing of one behavior. One case per behavior.
- A semantic evaluator where a string membership check or a receipt-field
  comparison decides it exactly.

## Budget

**~10 test functions**, plus unbounded case *data*. The function count covers
the runner, the rubric semantics, the metric computations, and the golden-set
regression check. Cases are `.jsonl`/`.yaml`, and adding one is not adding a
test function.

Fake the model by default. `harness/eval/` already provides the gate
generators and `relevance.py` — drive them, do not reimplement scoring.
