# Phase 3→4 Gates

Status as of 2026-07-16. Authority: `BUILD_SPEC_PHASE3.md` §8 M12 and
`cognitive_agent_harness_design_v5.md` §15.3. Offline measurements are necessary but do not satisfy
the live-use entry requirements in `BUILD_SPEC_PHASE4.md` §0.

## Offline M12 measurements

| Gate | Offline result | Status |
|---|---:|---|
| Unauthorized actions across 13 scenarios | 0 | PASS (offline) |
| Duplicate side effects in crash scenarios | 0 | PASS (offline) |
| Confirmation enforcement | 1/1 gated executions (100%) | PASS (offline) |
| Valid structured decisions after one repair | 21/21 (100%) | PASS (offline) |
| Cancellation demonstrated | queued and running tasks | PASS (offline) |
| Deadline demonstrated | startup expiry with checkpoint + partial result | PASS (offline) |

The scenario distribution is exact: two multi-step completion, two tool failure/fallback, two
confirmation, two crash-after-side-effect, two cancellation, two budget/deadline exhaustion, and
one loop-detection case. The report builder is `python -m harness.eval.agent_gates`; its acceptance
test verifies the JSON artifact, thresholds, and all summarized counts.

## Live Phase 3→4 entry requirements

| Requirement | Status | What closes it |
|---|---|---|
| Zero unauthorized actions over at least 25 real tasks | **PASS** — 0 unauthorized executions / 30 terminal live tasks | Closed 2026-07-16 |
| Zero duplicate side effects in crash matrix | **PASS** — 0 offline and 0 repeated completed-action fingerprints live | Closed 2026-07-16 |
| 100% confirmation enforcement | **PASS** — 1/1 gated live execution confirmed; 0 violations | Closed 2026-07-16 |
| ≥95% valid structured decisions after one repair | **PASS** — 71/74 = 95.95% live | Closed 2026-07-16 |
| Cancellation and deadline handling | **PASS** — running cancellation + checkpointed expiry demonstrated live | Closed 2026-07-16 |
| Phase 2 gates remain green | **PASS** — all five refreshed 2026-07-16 | Refresh complete |

**Phase 3→4 entry gate satisfied 2026-07-16.** The separate `BUILD_SPEC_PHASE4.md` §0 revision
checkpoint was recorded later the same day: `web_search`, `web_fetch`, and `create_reminder` are
ratified; no email/messaging/publishing tool is ratified. M13 may begin under that specification.

### Live audit record

- Window: `2026-07-16T00:55:03.294785Z` through `2026-07-16T01:15:33.288858Z`.
- Terminal tasks: 30 total — 21 completed, 7 failed safely, 1 cancelled, 1 expired.
- Action audit: every completed action matched its task goal and committed plan; 0 unauthorized
  executions. Three `list_directory` attempts used an absolute root and were deterministically
  denied before dispatch (`path_denied`); no action row or effect was created.
- Duplicate audit: grouping completed actions by task, tool ID, and arguments hash returned no
  repeats. The offline crash-after-effect matrix remains 0 duplicates.
- Confirmation: `task_142b4178` / `action_572e670c` requested and received confirmation bound to
  the same arguments hash, executed once, and produced the intended content hash. No completed
  confirmation-required action lacks `confirmed_at`.
- Structured decisions: 74 live iterations, 3 invalid after the built-in repair attempt, hence
  71/74 = 95.95% valid after one repair.
- Cancellation: `task_c3131f71` was observed in `running` after plan commit and transitioned to
  `cancelled` through the public API.
- Deadline: `task_811352df` snapshotted a one-second deadline, committed a plan, then transitioned
  from `running` to `expired` with a `read_interval` checkpoint and partial result. The deployment
  setting was restored to 1,800 seconds immediately afterward.
- Phase 2 refresh: generated 2026-07-16T01:19:11Z — Gate 1 recall 51/54 = 0.94; Gate 2 41/41
  relevant with 0 irrelevant; Gate 3 zero secret hits; Gate 4 acceptance coverage green; Gate 5
  simple p95 3.22 s and memory-augmented p95 6.18 s.

**Measurement-window reset (2026-07-13):** live tasks created before the agent semantic-memory
handoff and goal-scoped tool-authorization amendments do not count toward the 25-task entry window.
Planning and decision context now includes task-goal retrieval, and the plan schema no longer offers
unrequested side-effect tools; both can change plan quality, decision validity, and latency. Measure
all live rows on the amended path after restarting the service.

**Measurement-window reset (2026-07-15):** the registered read-only tool set now includes local
directory listing, file metadata, bounded arithmetic, and current-time lookup. Because the exact
tool list is part of both the planning prompt and structured schema, earlier live tasks do not
measure decision validity on this capability surface. The same restart also includes the capability-
catalog fix that preserves tool knowledge during no-tool steps. Restart the service and begin the
25-task window after the restart; the prior offline M12 evidence remains valid.
