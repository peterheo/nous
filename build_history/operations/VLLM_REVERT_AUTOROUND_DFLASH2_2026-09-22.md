# Revert to Qwen3.8-27B-W4A16-AutoRound + DFlash2, thinking off (2026-09-22)

## Incident

- 2026-09-21 12:23 EDT `vllm-gen` was switched to Swift-Qwen3.8-27B + DFlash2
  with `--default-chat-template-kwargs '{"enable_thinking": true}'`; 2026-09-22
  09:29 EDT to syv-fast + MTP, also thinking on. `config.toml`'s
  `[llm] reasoning_headroom_tokens = 0` assumes thinking off
  (`config.toml:26-28`) and was never updated to match.
- Effect: reasoning tokens billed against `max_tokens`. Two chat-started tasks,
  `task_826c2e31` (18:37Z) and `task_e89321a4` (18:54Z, "whats the weather for
  today?"), failed at planning with `P0_OUTPUT_TRUNCATED` at the 900-token
  cap. The retrieval judge also degraded (`judge_error`) around the same
  window — inferred same root cause, not independently isolated.
- Live probe during diagnosis: a one-step JSON plan request returned 92
  completion tokens, 80 of them `reasoning_tokens`.
- Separate, unrelated: `job_cd6578c7` (scheduled gmail check,
  `schedule_bf1edd0b`) died at 12:00Z with `ConnectError` — `vllm-gen` was
  stopped 07:59:26 EDT for the swap; worker retries span ~1 minute. Not part
  of the thinking-mode question.

## Measurement

A real plan call (`produce()` message assembly, real core memory,
deterministic retrieval without the judge), 13 goals × {off: thinking
disabled, 900-token cap; on: server-default thinking, 900+4096; medium:
`reasoning_effort=medium`, 900+4096} × 2 reps = 78 calls. Grades assigned
blind by the lead before unblinding (partial blinding — `off` reps are
byte-identical at temperature 0).

| variant | valid | truncated | median / p90 latency | median reasoning tok | blind quality (0-2) |
|---|---|---|---|---|---|
| off | 26/26 | 0 | 1.7s / 4.3s | 0 | 1.27 |
| on | 23/26 | 3 | 14.4s / 28.4s | 1500 | 1.69 |
| medium | 24/26 | 2 | 11.9s / 33.9s | 1009 | 1.54 |

- Excluding goals whose required tool was absent from the probe registry (G2
  gmail, G4/G7 `create_reminder`): off 1.60, on 1.75, medium 1.55 — no
  meaningful difference once those are removed.
- Every `off`-variant zero is one failure class: when the needed tool is
  absent, the non-thinking planner writes a step claiming the effect anyway —
  G9 "Post a tweet" with `tools=[]` and asserted criterion "tweet is posted";
  G2 gmail call assigned `web_search`; G4/G7 "create the reminder" assigned
  `next_occurrence`/`add_duration`. Thinking variants named the absence every
  time. **`validate_plan` accepted all of these** — a harness gap independent
  of thinking mode, not fixed by this revert.
- Thinking still truncated at 4996 tokens on G5/G7/G10 ("Plan my weekend" —
  1/4 thinking runs produced a plan).
- Caveats: probe registry omitted MCP tools and `create_reminder` (production
  has them), n=2 per cell, single grader.

Raw data: probe.py, results.jsonl, blinded.md, key.json, grades.json,
summary.md — ephemeral scratch, not committed; this table is the durable
record.

## Decision (operator, 2026-09-22)

Thinking off. `vllm-gen` restored to the pre-2026-09-21 config: Qwen3.8-27B
AutoRound W4A16 + DFlash2 draft (`DFLASH_TOKENS=7`), FLASH_ATTN, bf16 KV,
pinned `--kv-cache-memory`, `MAX_LEN=65536`, vLLM venv 0.27.1,
`enable_thinking: false`, sampling override temperature 0.4/top_p 0.9/top_k
20. `reasoning_headroom_tokens` stays 0 — this is the documented config it was
set for, not a new switch. **The fabricated-effect validator gap
(`validate_plan` accepting a step assigned to the wrong tool, or claiming an
effect with no tool at all) is open, pending a separate operator decision.**
This revert does not touch it.

## What was done

- `cp -p start_vllm_nous.sh start_vllm_nous.sh.syv-fast-mtp-2026-09-22` —
  preserved the syv-fast + MTP + thinking-on script that was live.
- `cp start_vllm_nous.sh.bak-2026-09-21 start_vllm_nous.sh` — byte-identical
  restore, no hand edits. Confirmed `enable_thinking: false` at line 128
  (`grep -n enable_thinking`) before and after restart.
- `vllm-gen.service`: `Description=` changed to `vLLM generation server
  (Qwen3.8-27B AutoRound W4A16 + DFlash2, thinking off, vLLM 0.27.1, port
  11235)`. Every other line byte-identical — `diff` against
  `/root/qwen-serving/vllm-gen.service.bak-2026-09-22` (saved before the edit)
  shows only the `Description=` line differs. `systemctl daemon-reload`,
  `systemctl restart vllm-gen`. Nothing else restarted — the nous container
  and llama-embed were untouched.

## Verification, restart at 2026-09-22 15:24:27 EDT, ready 15:25:13 (45s — warm compile cache)

1. **Model/speculator loaded** — `vllm.log` non-default args:
   `model_tag: /root/qwen-serving/models/Qwen3.8-27B-W4A16-AutoRound-fast`,
   `speculative_config: {'method': 'dflash', 'model':
   '.../Qwen3.8-27B-DFlash2-W4A16', 'num_speculative_tokens': 7}`,
   `default_chat_template_kwargs: {'enable_thinking': False}`. Confirmed:
   `DFlash2 lookup-augmented drafting on (k=7 ...)` and `Capturing model for
   DFlash2 speculator...`.
2. **Thinking off** — POST `/v1/chat/completions`, no
   `chat_template_kwargs`, `max_tokens: 900`, `response_format` json_schema
   `{"steps": [string]}`, prompt "one-step plan to get today's weather":
   `usage = {"prompt_tokens": 23, "completion_tokens": 26, "total_tokens":
   49}` — no `reasoning_tokens` key at all. `message.reasoning = None`,
   `finish_reason = "stop"`, valid JSON content
   `{"steps": ["Search for 'current weather in [your location]' on a search
   engine or weather app."]}`.
3. `sh deploy/check-nous.sh` → `Harness status: ok`, worker alive
   (crashes=0), `Last LLM call: ok=True`, exit 0.
4. `uv run pytest -m live tests/live/test_chat_probes.py -q` → **4 passed, 1
   skipped** in 54.41s — same pattern as every prior config change on this
   deployment.
5. The 4 passing live probes are ≥3 real generations against the restarted
   server, satisfying the runtime-OOM check (startup passing alone is not
   enough, per the DFlash2 trial history in this directory).
   `systemctl show -p NRestarts vllm-gen` → `NRestarts=0`, unchanged since
   restart. `journalctl` and `vllm.log` since the restart show no
   `EngineDeadError` and no OOM outside two expected transient
   `expandable_segments` allocator warnings during each of the two startup
   profiling passes (both processes recovered and proceeded normally —
   consistent with this deployment's known startup behavior, not a
   request-triggered crash).

Final check: `cmp start_vllm_nous.sh start_vllm_nous.sh.bak-2026-09-21` exits
0 — byte-identical.

## Backups kept

- `start_vllm_nous.sh.syv-fast-mtp-2026-09-22` — the syv-fast+MTP+thinking-on
  script that was live before this revert.
- `vllm-gen.service.bak-2026-09-22` — the unit file before the Description
  edit.
- `start_vllm_nous.sh.bak-2026-09-21` — the source restored from (unchanged).

No backups deleted.
