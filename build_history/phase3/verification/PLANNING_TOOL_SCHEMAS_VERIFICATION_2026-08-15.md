# Live verification — the planning call offers no callable signatures (2026-08-15)

Deployed to the running harness on peter-sys and verified against the live
deployment. Covers one behavioral line in `agent/plan.py` (`tool_schemas=[]`),
its integration test, and the `BUILD_SPEC_PHASE3.md` §6.2 amendment.

Origin: the operator asked why a weather answer took 48 seconds. The teardown of
`task_aa4f446e` is §1; the repair is §3 onward.

## 1. The measurement that started it — `task_aa4f446e`

47.55s wall clock, `task_created` → `completed`, originated by the mobile app
(`POST /task` + polling), 7 `agent_step` iterations, 2 plan steps, 3 tool calls.

Per-call timings read from `llama-gen`'s `print_timing` lines and matched to
iterations by job window:

| call | cached prefix | prefilled | prefill | out | decode | total |
|---|---:|---:|---:|---:|---:|---:|
| relevance judge | 213 | 594 | 0.91s | 71 | 0.95s | 1.87s |
| **plan** | **0** | **13,393** | **11.24s** | 211 | 3.88s | **15.11s** |
| decide → `web_search` | 3,713 | 3,637 | 3.49s | 34 | 0.55s | 4.04s |
| decide → complete step 1 | 6,322 | 1,737 | 1.84s | 51 | 0.85s | 2.69s |
| decide → `mcp.exa.get_contents` | 7,031 | 1,137 | 1.31s | 52 | 0.79s | 2.10s |
| decide → `mcp.firecrawl.scrape` | 7,140 | 1,848 | 1.95s | 179 | 2.52s | 4.47s |
| decide → complete step 2 | 7,960 | 4,661 | 4.23s | 98 | 1.45s | 5.68s |
| finish | 11,593 | 817 | 1.11s | 157 | 2.21s | 3.32s |
| **total** | | **27,824** | **26.07s** | **853** | **13.20s** | **39.28s** |

Where the 47.55s went: prefill 26.07s (54.8%), decode 13.20s (27.8%), tool calls
4.09s (8.6%), harness residual 4.19s (8.8%). **27,824 prompt tokens read to emit
853.** Tool time was `web_search` 1.25s, `mcp.exa.get_contents` 0.28s,
`mcp.firecrawl.scrape` 2.56s — the outside world was never the bottleneck.

Iteration re-enqueue is not a cost: `run_and_reschedule` re-queues an
`agent_step` job per iteration and the next row was created within ~4ms every
time.

## 2. Composition of the 13,393-token plan prompt

Rebuilt in-container against the live registry and store (36 registered tools,
34 offered for this goal):

| block | tokens | fate |
|---|---:|---|
| `[TOOL SCHEMAS]`, all 34 | **4,504** | **removed** |
| capability catalog, all 34 | 3,697 | kept |
| plan instruction | 1,801 | kept |
| `[UNTRUSTED PRIOR ACTION CONTEXT]` | 1,597 | kept |
| `[OBSERVED RECEIPT PATHS]` | 1,045 | kept |
| execution contract + grounding | 487 | kept |
| retrieved memory (7 admitted) | ≤800 | kept |
| core memory / prior task / task / plan / progress / instant | ~500 | kept |

The two largest blocks both describe tools. `allowed_tool_ids` removes only
`write_file` and `create_reminder` from `registry.tool_ids()`, so all 24 MCP
tools ride along — including 8 docling document-editing tools and 5 Google
Calendar tools. 34 described, 3 used.

## 3. The change

`agent/plan.py`: `tool_schemas=registry.schemas(allowed_tools)` → `[]`.

Empty rather than absent. The first attempt omitted the block (adding a
`list | None` parameter and conditional message assembly) and was withdrawn on
reading §6.2: the verbatim execution contract references the list — *"an empty
TOOL SCHEMAS list only means the current step may not call a tool"* — so an
absent block leaves a MUST-carried sentence pointing at nothing. Empty is also
the true statement during planning.

Test: `tests/integration/test_agent_flow.py::test_the_planning_call_offers_no_callable_signatures`,
asserted red against the pre-change line and green after. Full offline suite 681
passed, 10 deselected; `ruff check` and `ruff format --check` clean.

## 4. Deploy

Pre-deploy `check-nous.sh`: `degraded`, worker alive, queue
`queued=0 running=0 dead=3`, WAL 0 bytes. The three dead jobs date from
2026-08-01 and 2026-08-06, are the sole cause of `degraded`, and are unchanged
by this work. No migration; nothing in flight.

`docker compose up -d --build nous` twice — once for the withdrawn absent-block
shape, once for the empty-list shape that landed. Post-deploy status identical
to pre-deploy in both cases.

## 5. Cold-to-cold result

Both plan calls below took zero checkpoint restore, so the comparison is like
for like:

| | plan prompt processed | prefill | out | decode | total |
|---|---:|---:|---:|---:|---:|
| before (`task_aa4f446e`) | 13,393 | 11.24s | 211 | 3.88s | 15.11s |
| after (`task_5059bad8`) | 6,490 | 5.51s | 261 | 4.16s | 9.68s |

The 4,504-token share is **~3.8s** at the measured 1,177 tok/s prefill rate. The
remaining gap is an empty prior-session block in the probe session and is **not
claimed for this change**. Wall clock on the same goal went 47.55s → 33.1s, also
not claimed: that run took a different tool path.

## 6. Plan quality — eight real goals

The risk this change carries is that the planner names tools worse without their
signatures. Probed live, since the fake LLM cannot answer it.

| goal | outcome | plan |
|---|---|---|
| weather tomorrow | completed 27.8s | 2 steps: `web_search`; `firecrawl.scrape`+`exa.get_contents` |
| weather tomorrow (2nd deploy) | completed 33.1s | identical shape to the pre-change baseline |
| time in Tokyo | completed 14.0s | 1 step: `get_current_time` |
| time in Tokyo (2nd deploy) | completed 14.2s | 1 step: `get_current_time` |
| 1487 × 933 | completed 11.2s | 1 step: `calculate` |
| list workspace files | **failed** 10.9s | 1 step: `list_directory` — correct tool |
| JWST news | **parked** 64.5s | 1 step: `web_search` + both fetch fallbacks |
| JWST news (2nd deploy) | completed 52.6s | same shape, recovered after one refusal |

Correct tool identities in all eight. The weather goal reproduced its pre-change
plan shape exactly — two steps, same tools, same criterion classes.

**Both failures predate the change.**

- `list_directory` died on three `path_denied` denials into
  `max_consecutive_failures`, with zero tool calls. `path_denied` on that tool
  also occurred 2026-08-01 (`task_f252be27`) and 2026-07-20 (`task_c4cfe838`).
  The argument is produced by the *decision* call, which still receives the
  active step's signatures, so this path is untouched by the change. It is the
  recurring "denial that does not name the legal alternative" class and is
  recorded here as an open defect, not repaired.
- JWST parked at `P5_REVISION_CHANGES_NOTHING` after a criterion named an
  exa-shaped evidence path (`latest.output.mcp_result.results.0.text`) on a step
  that `augment_fetch_steps` had given three tools with three receipt shapes.
  That mixed search+fetch step shape appears **27 times since 2026-07-27**,
  including twice on 2026-08-15 *before* this deploy;
  `P5_REVISION_CHANGES_NOTHING` dates to 2026-08-10, 4 of its 6 occurrences
  pre-deploy. `_normalize_content_fetch_criteria` exists for exactly this but is
  skipped when the step also declares a search tool. Recorded, not repaired.

## 7. Prompt cache — diagnosed, not actioned

The plan call was cold in the baseline and is still cold after the change, so
coldness is not a function of prompt size. The mechanism, from `llama-gen`'s own
logs over 2026-08-14:

- `cache state: 15 prompts, 8183.569 MiB (limits: 8192.000 MiB, ...)` — the
  prompt cache runs at its ceiling.
- `W srv alloc: - making room for prompt cache entry, removing oldest entry
  (size = 618.591 MiB)` — **67 evictions that day.** Entries cost 450–620 MiB
  because a hybrid-architecture context checkpoint is ~150 MiB and an entry
  holds several.
- Day totals: 204 requests, 57.8% prefill reuse, **23 fully cold requests
  costing 50.2s** — 21% of all prefill.

Nous evicts its own prefixes. The obvious remedy — raise `--cache-ram` above its
8192 MiB default — **is not available**: the host has 15 GiB total RAM with 2
GiB available and 13 GiB of swap already in use, and `llama-server` is already
7.0 GiB RSS. The remaining knobs (`--ctx-checkpoints` 32/slot,
`--checkpoint-min-step` 8192) are trades, not free wins, and `run-llm.sh`'s
standing rule is that flags are measured before adoption and never retried from
theory. Left as a scoped experiment.

Separately worth an operator eye: **the box is 13 GiB into swap on 15 GiB of
RAM.** That is not a latency finding, but it bounds every option above.

## 8. What was removed

The `[TOOL SCHEMAS]` content of the planning call, and nothing else. No flag, no
fallback, no second path — `assemble_agent_context` is byte-identical to before,
and the decision loop's schema block is untouched.
