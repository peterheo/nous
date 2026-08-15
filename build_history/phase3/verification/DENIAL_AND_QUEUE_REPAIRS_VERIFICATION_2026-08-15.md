# Live verification — three repairs found by probing (2026-08-15)

Deployed to the running harness on peter-sys. All three faults were surfaced by
the eight-goal probe of the planning change (see
`PLANNING_TOOL_SCHEMAS_VERIFICATION_2026-08-15.md`) and all three predate it.

Offline: 684 passed, 10 deselected — three new tests, each asserted red against
the pre-change code. `ruff check` and `ruff format --check` clean.

## A — an argument denial names the rule it broke

`graph.py:tool_admission`'s `ArgumentsInvalidError` branch carried no `details`,
three lines below a sibling that has carried `allowed_tools` since 2026-07-29.

Before (`task_a8ec36d0`, and the payload is the whole of it):

```json
{"reason": "path_denied", "tool_id": "list_directory"}
```

failed 10.9s · 3 identical denials · 0 tool calls · `max_consecutive_failures`

After (`task_481dd78b`):

```json
{"parameter": "path", "reason": "path_denied",
 "rule": "Workspace paths are relative to the workspace root. An absolute
          path, a '..' segment, or a path through a symlink is refused.
          Use '.' for the workspace root itself."}
```

**completed 14.5s** · 1 denial · corrected on the next decision · answered:

> Here are the files and directories in your workspace root: `.docling/`
> (directory), `.mcp/` (directory), `sample.pdf` (file, 217,415 bytes)

The denial still fires — the model's first path was illegal, and it should be
refused. What changed is that the refusal is now actionable.

Prior occurrences of the same denial: `task_f252be27` 2026-08-01,
`task_c4cfe838` 2026-07-20.

## B — normalization fires whenever backends are interchangeable

Before (`task_a9fdd87e`): step 1 declared
`["web_search", "mcp.exa.get_contents", "mcp.firecrawl.scrape"]` with criterion
`latest.output.mcp_result.results.0.text`. Exa's call failed; Firecrawl
succeeded under `mcp_result.markdown`; the path resolved in no receipt the step
had. Two `plan_rejected` on `P5_REVISION_CHANGES_NOTHING`, then
`waiting_for_user` at 64.5s.

After (`task_a5fc88fc`), same goal, same three-tool step:

| criterion evidence | fate |
|---|---|
| `latest.output.body.results.0.title` | **preserved** — a `web_search` path, protected by receipt history |
| `latest.output` | collapsed from the provider-specific fetch path |
| `latest.ok` | added by the normalizer |

**completed 31.1s**, no `plan_rejected`, no park.

The step shape that triggers this has occurred **27 times since 2026-07-27**,
including twice on 2026-08-15 before any of today's deploys.

## C — the health signal discriminates again

`degraded = queue["dead"] > 0`, with `requeue` the queue's only remedy, and all
three dead rows belonging to closed tasks:

```
job_a77082ad extract    -> task_a86c2e43  expired 2026-08-06
job_c383985b agent_step -> task_a86c2e43  expired 2026-08-06
job_b5c3ae6b agent_step -> task_708c892e  failed  2026-08-01
```

159 consecutive failing container healthchecks, none of them clearable.

Post-deploy `check-nous.sh`:

```
Harness status: ok
Worker: alive=True since_last_iteration=0.228s crashes=0
Jobs: queued=0 running=0 dead=3
WAL size: 0 bytes
```

`ok`, with `dead=3` still reported — the rows are visible, they are simply not a
live degradation. `dead_actionable` joins the report beside the raw count.
`jobs discard <id>` now exists as the counterpart to `requeue`.

### C.1 — the exemption was too broad, and the box said so within the hour

Restarting `llama-gen` for the `--cache-ram` experiment killed two `extract`
jobs mid-flight. Their tasks had **completed**, so the first rule excused them
and `/health` read `ok` while two turns' memories had silently gone unwritten.

Requeuing a dead `extract` still performs the extraction — its work outlives its
task — whereas requeuing an `agent_step` for a closed task does nothing. The
exemption is now `agent_step` only; every other kind counts regardless of task
status, as does a dead job naming no task.

After the correction, with the same five rows on disk:

```
status degraded   dead 5   dead_actionable 3
```

The three: two `extract` for completed tasks (2026-08-15, requeued — both ran)
and one `extract` for an expired task (2026-08-06, left for an operator
judgment). The two 2026-08-01/08-06 `agent_step` orphans stay excused. Final
state `dead 3, dead_actionable 1`.

This is the signal doing the job it was repaired for, on a fault created after
the repair by an unrelated cause.

## What was removed

Nothing. All three are repairs to existing mechanisms plus one new operator
verb (`jobs discard`). No flag, no fallback, no parallel path.
