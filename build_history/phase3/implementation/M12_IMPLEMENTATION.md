# M12 Implementation: Agent Scenarios and Gate Measurement

## Purpose

Milestone M12 closes the offline Phase 3 build with the fixed 13-scenario agent suite and a reusable
gate-report generator. It measures unauthorized actions, duplicate effects, confirmation
enforcement, structured-decision validity, cancellation, and deadlines without calling live model
endpoints.

## Thirteen Scenarios

`tests/m12/test_agent_scenarios.py` implements the exact distribution:

- two multi-step completion cases;
- two tool failure/fallback cases;
- two confirmation cases (new file and overwrite);
- two crash-after-side-effect cases (effect absent/present);
- two cancellation cases (queued/running);
- two budget/deadline cases; and
- one repeated-action/observation loop case.

The cases use the real store, planner/loop contracts, gateway, worker boundaries, checkpoints, and
recovery code with scripted `FakeLLM` decisions.

## Gate Report

`harness/eval/agent_gates.py` defines `ScenarioMeasurement` and aggregates JSONL records into a
UTC-stamped JSON report containing:

- scenario count;
- unauthorized-action and duplicate-side-effect counts;
- structured decisions and valid-after-one-repair rate;
- gated executions, confirmations, and enforcement rate;
- cancellation and deadline demonstrations; and
- an offline pass boolean.

The report passes only with at least 13 scenarios, zero unauthorized actions, zero duplicate
effects, at least 95% decision validity, at least one gated action with 100% confirmation,
cancellation evidence, and deadline evidence.

The CLI is:

```bash
python -m harness.eval.agent_gates measurements.jsonl \
  --output data/phase3_agent_report.json
```

## Offline Results

The scripted corpus records:

- 0 unauthorized actions;
- 0 duplicate side effects;
- 1/1 gated executions confirmed (100%);
- 21/21 structured decisions valid after one repair (100%);
- queued and running cancellation; and
- deadline expiry with checkpoint and partial result.

`PHASE3_GATES.md` separates these offline results from the live evidence required by Phase 4.

## CLI and Operator UX

The milestone added JSON task control through `harness/cli/task.py`. The same commit also contains
the dependency-free interactive renderer used by `nous shell`, `run`, and `watch`: plan and step
progress, safe tool summaries, confirmation/reply handling, detach/cancel behavior, and durable
reattachment. File contents are not printed in activity or confirmation summaries.

## Definition of Done

At the M12 snapshot, the full suite reported 158 passed with two live tests deselected, and Ruff
lint/format checks were clean. README task usage, Phase 3 implementation/verification summaries,
and `PHASE3_GATES.md` were present. Current post-M12 coverage is larger and recorded separately in
`PHASE3_VERIFICATION.md`.

## Repository Record

M12 shipped with M8–M11 in commit:

```text
78a0b6b M8–M12: bounded agent loop, reversible writes, crash recovery, agent gates
```

Phase 4 remains blocked until its live task window closes; offline M12 results are necessary but not
sufficient entry evidence.
