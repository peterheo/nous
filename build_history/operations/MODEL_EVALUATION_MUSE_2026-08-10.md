# Muse-Glimmer-30B evaluated as the generation model, and reverted

- **Date:** 2026-08-10, on peter-sys
- **Trigger:** operator direction after the morning's outage — *"I want to use
  the muse model though."*
- **Status: REVERTED.** Qwen3.6-27B restored on latency evidence (§4). The
  llama.cpp patch, the service unit, and the measurements below are kept so
  the decision can be revisited cheaply.

## 1. The blocker, and why it was not configuration

llama.cpp b10356 routes this model's template to a dedicated handler,
`common_chat_params_init_muse_glimmer` (`common/chat.cpp:3096`), which decides
constraint with one line:

```c
// Constrained grammar whenever tools are offered.
auto include_grammar = has_tools && inputs.tool_choice != COMMON_CHAT_TOOL_CHOICE_NONE;
```

The handler contains no reference to `json_schema` or `response_format`. Nous
sends a schema and no tools, so no grammar was built. Confirmed on the wire:
a schema admitting exactly one document returned the prose *"The capital of
France is Paris."*, and the server logged `"grammar":""`.

The template has no `enable_thinking` variable, which is why passing that kwarg
changed nothing. It does have `reasoning_strength`, defaulting to `'high'` (§5).

## 2. Rejected: overriding the chat template

`--chat-template chatml` restores grammars, and structured calls became clean
and cheap — a valid plan in 246 completion tokens with no reasoning at all.
It fails on the plain path. Prompted outside its native format the model emits
its own channel markup as literal text:

```
to=self<|message|>In two sentences, what is the difference between a mutex and a semaphore?
[raw chain-of-thought]
Probably: A mutex is a binary synchronization primitive ...
```

A chat turn ends in a plain call, so every reply would have looked like that.
Disqualifying.

## 3. Adopted: the llama.cpp patch

`deploy/patches/llama.cpp-muse-glimmer-response-format.patch`, a ~15-line port
of `response_format` support from the GPT-OSS handler (the same shape of
channel format): derive `has_response_format` from `inputs.json_schema`, fold
it into `include_grammar`, bind the final `to=user<|message|>` channel to the
schema, resolve its refs, and make the grammar non-lazy when a schema is
required. The rule is `zero_or_more(start + analysis) + start + response_format`,
so only the final message is constrained and reasoning is untouched.

Verified: the one-document probe returned exactly that document, with reasoning
intact and separated into `reasoning_content` — the thing the ChatML override
lost. Plain chat came back clean. `task_941c51a4` completed end to end across 5
steps and 2 tool calls with no failures or revisions.

## 4. Why it was reverted: latency

Same goal, same 5 steps and 2 tool calls, same machine:

| Model | Task wall time |
|---|---:|
| Muse-Glimmer-30B | **5m04s** |
| Qwen3.6-27B | **42s** |

The cause is structural, not tuning. From the server's own per-request
timings the task was ~15 model calls averaging ~700 generated tokens each,
8–26s apiece, and nearly all of those tokens are reasoning. Generation runs
38–59 tok/s with draft acceptance 0.376 (mean accepted length 2.13 at
`n_max=3`), so the GPU is not the constraint — the token count is.

Knock-on: `[chat] inline_task_wait_s = 45` expires on almost every
chat-originated task, returning the fallback sentence instead of the answer.

Control-decision quality was also worse: *"Hey Nous, good afternoon!"* was
answered with `start_task`, and the resulting task made an
`mcp.exa.get_contents` call before being cancelled by hand. *"thanks!"* still
answered directly, so it was not universal.

## 5. `reasoning_strength`, measured but unused

The template renders `'Reasoning strength: ' + rs + '.'` from a
`reasoning_strength` variable defaulting to `'high'`, settable per request via
`chat_template_kwargs` or server-wide via `--chat-template-kwargs`. Against the
real plan prompt:

| Strength | Wall | Completion tokens | Reasoning chars | Plan |
|---|---:|---:|---:|---|
| `high` (default) | 52.7s | 2633 | 11281 | 2 steps, valid |
| `medium` | 38.5s | 1877 | 8073 | 2 steps, valid |
| `low` | 13.4s | 511 | 1575 | 2 steps, valid |

On a small structured probe the same ordering held: 8.1s/466 tokens at default
against 3.9s/197 at `low`, all valid, answers substantively identical.

`low` is 3.9× faster and produced the identical plan, which would have put the
task near 1–1.5 minutes. It was not adopted: the operator chose Qwen instead,
which is another 2–3× faster again and has no reasoning cost at all. Recorded
here because it is the first lever to reach for if this model is revisited.

## 6. State left behind

| Thing | State |
|---|---|
| `llama-gen.service` (Qwen3.6-27B) | enabled, active — the deployment |
| `llama-muse.service`, `/root/run-muse.sh` | installed, **disabled**; `Conflicts=llama-gen.service` |
| `[llm] reasoning_headroom_tokens` | back to `0`; 4096 is the measured Muse value |
| llama.cpp working tree | patch left applied — it only touches the Muse handler and cannot affect Qwen; the binary serving Qwen is the patched build |
| `deploy/patches/` | patch plus reference copies of the unit and run script |

Switching back is: `systemctl enable --now llama-muse.service`, set the
headroom to 4096, restart the container. Re-apply the patch after any llama.cpp
update or structured output silently degrades to prose.

## 7. Verification of the revert

Qwen restored, one-document probe returns exactly that document in 22 tokens,
and `task_0c0ced03` (the same weather goal) completed in **42s** across 5 steps
and 2 tool calls with no failures or revisions. Offline suite 662 passed.
