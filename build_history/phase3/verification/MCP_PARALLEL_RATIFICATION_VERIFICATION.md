# Verification — MCP parallel ratification and concurrent bridges

- **Verified:** 2026-08-08 against the running deployment on peter-sys
- **Commits verified:** `93eb966` (ratification surface), the bridge concurrency
  change, and the ack-route repair
- **Spec amendment:** `BUILD_SPEC_PHASE3.md` §5.1, ratified 2026-08-08
  (DECISIONS.md). `BUILD_SPEC_PHASE5.md` §9 unamended.
- **Full offline suite:** 622 passed, 6 deselected; ruff check and format clean
- **Verdict:** ratified and deployed; **no parallel batch observed executing**

## Method

Migration `0020` was applied to a copy of the live database before deploying,
then by the container's startup runner. `mcp.exa.search` and
`mcp.exa.get_contents` were ratified through the operator HTTP CLI —
`mcp policy … --confirmation not_required --parallel-safe` followed by
`mcp ack …` — and the durable result read back from the store.

## Acceptance Criteria

| Criterion | Evidence |
|---|---|
| Migration applies without loss | schema 20 on a live copy; 15 existing policies all `parallel_safe=0`; `integrity_check ok` |
| A capability switch defaults off | every pre-existing policy unratified after migration |
| Server content grants nothing | `test_a_server_calling_its_own_tool_read_only_earns_no_concurrency` — a tool advertising `readOnlyHint` registers `parallel_safe=False`, confirmation `always` |
| Ratification needs an acknowledged shape | `test_parallel_eligibility_requires_the_operator_to_have_acked_this_shape` |
| Drift withdraws it | `test_drift_withdraws_concurrency_with_the_rest_of_the_policy` |
| Ineligibility is structural, not a list | `test_parallel_safety_is_granted_never_inferred_from_an_mcp_hint` — an unratified MCP tool registers at `confirmation_policy: "always"`, which the existing unsafe-parallel check refuses |
| Bridges actually serve concurrently | `test_a_bridge_that_opts_in_serves_calls_concurrently` — a `threading.Barrier`, not a stopwatch |
| Responses stay correlated | `test_a_response_carries_its_own_request_id_when_calls_finish_out_of_order` |
| Stateful bridges stay serial | `test_the_runtime_is_serial_unless_a_bridge_asks_for_workers`; gmail and gcal keep `max_workers=1` because they cache an OAuth token in module globals |
| Completing a ratification refreshes the registry | `test_completing_a_ratification_does_not_leave_the_registry_stale` |
| Live ratification durable | both exa tools `parallel_safe=True` with `acked_snapshot_sha256` equal to the current snapshot |

## Observed executing (2026-08-08, updated)

`task_9c6e0837` dispatched two real batches: `batch_c3a04a9a`
(`exa.search` + two `exa.get_contents`, 04:43:50, all three settled 04:43:52)
and `batch_3b7a5466` (three `exa.get_contents`, 04:47:24, settled 04:47:25).
Admission, concurrent execution, declared-order completion, and the
`parallel_actions_dispatched` audit event all behaved. Three calls in one to
two seconds against roughly nine seconds each sequentially.

The same task surfaced a defect the batches made reachable: `latest` resolved
to a single receipt in the deterministic validators while
`evaluate_observational` searched the whole step, so a criterion naming a field
carried by the batch's *first* member could never pass. Repaired the same day —
see the PROGRESS entry and `tests/unit/test_validators.py`.

## What is still not proven

**No live task has completed through the repaired criterion path.** The
batches above prove admission, concurrency, ordering, and the audit event; the
`latest` repair that followed them has offline coverage
(`tests/unit/test_validators.py`) and a clean deploy, but no task has yet run
end to end on it.

Two things the repair deliberately does not address, both visible in
`task_9c6e0837`. The planner wrote three differently-worded criteria that
compiled to one identical validator expression, so a step of that shape now
completes on its search member alone — a planning-quality problem, not an
evaluation one. And two `finish` decisions were truncated at
`max_output_tokens_finish = 2048` while trying to emit three menus, which is a
budget question of its own.

## Carried forward

`/health` still reports `degraded` on the three jobs dead since 2026-08-06,
unchanged by this work and still awaiting a decision on whether a dead job
whose task has gone terminal should count toward the predicate.
