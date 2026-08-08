# Live verification — planner latency repairs (2026-08-08)

Deployed `668e08a` to the running harness on peter-sys and verified against the
live deployment. Covers the four repairs in that commit: the plan-grammar
constraint, the two context-ordering moves, and the observed receipt-path offer.

## Deploy

Pre-deploy: `check-nous.sh` reported `degraded`, worker alive, queue
`queued=0 running=0 dead=3`, WAL 0 bytes. The three dead jobs predate this work
and are unchanged by it; nothing was in flight.

Pre-migration copy taken through the sqlite backup API to
`/data/harness.db.pre-0021` (385 actions, `integrity_check` ok, version 20),
following the existing `pre-00NN` convention on the volume.

Migration `0021_actions_tool_lookup.sql` was first run against a *copy* of the
live database: version 20 → 21, `integrity_check` ok, 385 actions and 336
memories intact, second run a no-op, and the per-tool receipt query moved from
`SCAN actions` + temp B-tree to `SEARCH actions USING INDEX idx_actions_tool`.

`docker compose up -d --build nous`, then post-deploy: schema version 21, index
present, `integrity_check` ok, 385 actions / 336 memories, worker alive, queue
empty. Status remains `degraded` from the same three pre-existing dead jobs.

## Cache reuse — the thing being repaired

Eleven agent-sized calls (>1500 tokens) across two live tasks:

| prompt | re-prefilled | reuse | cost |
|---:|---:|---:|---:|
| 8910 | 8910 | 0.0% | 7.49s |
| 4029 | 1243 | 69.1% | 1.41s |
| 4494 | 981 | 78.2% | 1.29s |
| 4313 | 335 | 92.2% | 0.75s |
| 8173 | 5387 | 34.1% | 4.67s |
| 3327 | 541 | 83.7% | 0.78s |
| 3379 | 124 | 96.3% | 0.51s |
| 4200 | 1414 | 66.3% | 1.53s |
| 4309 | 625 | 85.5% | 0.88s |
| 11761 | 7968 | 32.3% | 7.01s |
| 11550 | 305 | 97.4% | 0.79s |

**Median reuse 78.2%, against a 30.2% baseline** over the 151 requests measured
before the change. **One fully cold call of eleven, against 46 of 108** agent-
sized requests before. The single cold one is the first call after the container
restart, when the prompt cache is empty by construction.

The last row is the clearest single result: an 11,550-token prompt re-prefilling
305 tokens in 0.79s. Before the change a prompt that size at a step transition
re-prefilled in full.

The two rows near 33% are consistent with the known, deliberately unrepaired
cost — the 1504-token planning instruction sits behind the volatile boundary,
and hoisting it was measured and rejected (DECISIONS.md, same date).

## Behavior

`task_2ca7b341` — "What's on my calendar today?" — completed, 3 decisions, 1
tool call, 22.5s, one plan step, correct answer. Criterion:
`observational | latest.ok`, so the `oneOf` grammar produced a complete
criterion.

`task_22415a46` — "Find the current top story on Hacker News and summarise it"
— completed, 5 decisions, 2 tool calls, 32.7s. Both steps carried resolvable
evidence:

- `web_search` → `latest.output.body.results`
- augmented fetch → `latest.output` and `latest.ok`

The first is the exact HTTP-envelope path that was historically got wrong as
`latest.output.results` or `latest.output.body.status_code`, and it is the
defect the observed-path offer exists to prevent.

Both tasks: `revisions: 0`, `failures: 0`, `consecutive_failures: 0` — no
refusal, no replan, no dead path.

## Not verified here

Sustained effect on the failure rate and on the slow tail. The pre-change
figures come from 98 tasks over two weeks; two clean tasks do not measure a
29% failure rate. Re-measure the same way after the next fortnight of real use:
`decision_refused` details for dead paths, task wall-clock split by whether a
dead path was hit, and prefill share from the `llama-gen` journal.
