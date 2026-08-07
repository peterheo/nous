# E1 deploy and the 5-run weather ceremony — 2026-08-01

The HTTP-guidance correction (`AGENT_STEP_EFFICIENCY_WORK_SPEC.md` → E1) was
deployed to the live harness, and the ceremony the investigation plan reserved
(`AGENT_STEP_EFFICIENCY_INVESTIGATION.md` → Method 5) was run against it.

Deploy: `docker compose up -d --build nous`, image
`nous-harness:latest` at 17:07Z. The deployed `_OBSERVATION_GUIDANCE` was read
back out of the container before the ceremony started. Health reports
`degraded` before and after for one pre-existing dead job, `job_b5c3ae6b` from
02:20Z — the 400 Bad Request already recorded in
`LATENCY_INVESTIGATION_2026-08-01.md` §2. Nothing was requeued.

## Runs

Goal, five times, sequentially, through `python -m harness.cli.task run`:
"Hi Nous, what's the weather for tomorrow?"

| run | task | wall clock | steps | tools | revisions | stall signals |
| ---: | --- | ---: | ---: | ---: | ---: | --- |
| 1 | `task_fb29d9ef` | 56.3s | 5 | 2 | 0 | none |
| 2 | `task_ea6083d0` | 60.3s | 5 | 2 | 0 | none |
| 3 | `task_10202899` | 58.3s | 6 | 3 | 0 | none |
| 4 | `task_79ce40cf` | **116.6s** | 8 | 2 | 2 | 4 refusals, 2 loops |
| 5 | `task_9642d989` | 52.3s | 5 | 2 | 0 | none |

All five completed with a correct forecast. Median 58.3s, mean 68.8s. Run 3's
`failures: 1` is a genuine `web_search` transport failure, retried
successfully on the next iteration — not a stall.

Against the plan's five-run history (327.0s, 87.9s, 38.5s, 142.5s, 79.8s;
median 87.9s, steps 18/5/4/6/7): median wall clock is down and the 18-step
outlier does not recur. **That comparison is confounded** — those runs span
several code versions, and the prompt-cache split, the context-budget cap, MTP,
and E1 all landed between the earliest of them and today. Nothing here isolates
E1's contribution to wall clock, and no such claim is made.

## What E1 actually proves

The defect E1 targeted did not recur in any of the five runs.
`latest.output.body.status_code` — the path the guidance previously invited,
which had fired three times in recorded history — appears zero times. Four of
five plans wrote the corrected sibling path `latest.output.status_code`, and
two also wrote `latest.output.body.results`:

```text
task_fb29d9ef plan v1 seq1 tools=['web_search']
  [observational] latest.output.status_code
  [observational] latest.output.body.results
```

That is the narrow claim E1 was scoped to, and it holds.

## What the one stalled run says instead

`task_79ce40cf` is the useful failure. It wrote the **correct** path and still
burned 4 refusals, 2 loops, and 2 revisions:

```text
plan v1 seq1  observation_field_true(latest, latest.output.status_code)
              "Search returned results with status 200."   → boolean field check
plan v1 seq2  observation_field_true(latest, latest.output.mcp_result.success)
              "Page content was fetched successfully."     → boolean field check
plan v3 seq1  asserted, claimed=true
```

`observation_field_true` passes only on `value is True`
(`harness/agent/validators.py:204`). `status_code` resolves to `200`, so the
criterion is unsatisfiable by construction, and the refusal detail —
`"boolean field check"` — says only that a boolean check failed. It does not
distinguish "field absent" from "field found but not `True`", though `_field`
already returns both facts at `validators.py:199`.

Two consequences for the investigation:

1. **The failure mode moved one layer down, and the detail problem came with
   it.** Finding 1 identified `"observational evidence"` from
   `validators.py:318,336` as the uninformative-detail case. `"boolean field
   check"` is the same defect on the deterministic validator, and the corpus
   analyzer does not count it — Q3 reconstructs only bare *observational*
   failures. The Q3 result (5 of 39 falsy, 34 absent) therefore understates the
   uninformative-detail population rather than closing the question.
2. **The revision hollowed out the check.** Plan v3 replaced a failing
   deterministic criterion with an `asserted` one carrying `claimed: true` —
   the Q5 concern, observed live rather than inferred from a census. The task
   still answered correctly, but the last version verified nothing.

## Stall tax, unchanged; stall frequency, unmeasured

The four clean runs sit at a 57.3s median against the stalled run's 116.6s — a
59.3s gap, consistent with the corpus weather stratum's 74.3s. The per-stall
cost is not improved by E1 and was never expected to be. Stall *frequency* is
1 of 5 here against 18 of 27 in the corpus stratum, but n=5 against a corpus
that mixes months of code versions is not evidence of a rate change, and the
one stall reached its refusals through a validator E1 does not touch.

## Verification

Focused tests and lint were re-run unchanged before the deploy: 48 passed;
`ruff check` and `ruff format --check` clean over
`build_history/phase5/analysis/agent_step_efficiency.py`,
`tests/unit/test_agent_step_efficiency_analysis.py`,
`tests/integration/test_agent_flow.py`, and `harness/agent/plan.py`. No
database write, config switch, or behavior change beyond E1 was part of this.
