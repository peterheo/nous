# GGUF-on-vLLM control trial: three failures, stopped (2026-08-17)

Operator question this was meant to answer: since vLLM became the generation
server, its plans over weather goals run measurably more verbose than
llama.cpp's did — 256 plan tokens against 162 at the same 2 steps, ~3.5 s of
extra planning latency per call. Both engines have thinking disabled, run
identical sampling, and `chat_structured` sends `temperature: 0`, so decoding
is greedy on both — which leaves quantization as the leading explanation, but
only by elimination. Loading the *exact* llama.cpp GGUF weights
(`Qwen3.8-27B-UD-Q4_K_XL.gguf`) under vLLM would isolate the one variable that
still differs: same weights, same engine as production, same everything else.
If plans stay verbose under vLLM+GGUF, the engine is implicated; if they
shorten, the quantization is. That is the control this file records the
attempt to build, and the reason it was abandoned before running a single
generation.

No harness code or config was touched. This is a serving-environment
experiment on `/root/qwen-serving/`, fully reverted — see "Cleanup" below.

## Why an out-of-tree plugin was needed

vLLM 0.27.1 ships no in-tree GGUF support. `gguf` does not appear in
`QUANTIZATION_METHODS` in
`vllm/model_executor/layers/quantization/__init__.py`; support was moved
out-of-tree to `vllm-project/vllm-gguf-plugin` following the in-tree
deprecation tracked at vllm-project/vllm#39583. The plugin's 0.0.5 release
(2026-08-10) ships prebuilt `cp310-abi3-manylinux_2_28_x86_64` wheels, so
installation needed no CUDA compile — material here because the box's `nvcc`
is 12.4 while the installed vLLM's torch is `2.13.0+cu130`; a source build
against that mismatch would likely have failed on its own, before ever
reaching the model-loading question this trial was about.

Installed with `--no-deps` plus `gguf>=0.17.0` into `/root/qwen-serving/venv`.
It registered cleanly: every one of the three startup logs opens with

```
INFO 08-17 15:5x:xx [__init__.py:112] Registered model loader `<class 'vllm_gguf_plugin.loader.GGUFModelLoader'>` with load format `gguf`
INFO 08-17 15:5x:xx [config.py:459] Registered config parser `<class 'vllm_gguf_plugin.config_parser.GGUFConfigParser'>` with config format `gguf`
```

via the `vllm.general_plugins` entrypoint (`vllm_gguf_plugin:register`),
adding a `gguf` load format and config parser. The launch command
(`/tmp/.../scratchpad/start_gguf.sh`) pointed `vllm serve` straight at the
production GGUF path with the production sampling flags:

```
exec venv/bin/vllm serve /root/models/qwen38-27b/Qwen3.8-27B-UD-Q4_K_XL.gguf \
  --tokenizer /root/qwen-serving/models/Qwen3.8-27B-W4A16-AutoRound \
  --served-model-name local --host 0.0.0.0 --port 11235 \
  --gpu-memory-utilization 0.90 --max-model-len 32768 --max-num-seqs 8 \
  --kv-cache-dtype fp8 --max-num-batched-tokens 2048 \
  --default-chat-template-kwargs '{"enable_thinking": false}' \
  --override-generation-config '{"temperature":0.4,"top_p":0.9,"top_k":20}'
```

Startup confirms the resolved architecture and the intended load path in every
attempt: `INFO [model.py:645] Resolved architecture: Qwen3_5ForCausalLM`,
`quantization=gguf` in the V1 engine config dump, and
`Using fp8 data type to store kv cache` — the same recipe as the vLLM trial
recorded in `VLLM_TRIAL_2026-08-17.md`, with the GGUF file dropped in.

## Three failures, each reached only after patching past the last

All three tracebacks bottom out inside
`vllm_gguf_plugin/weights_adapter/default.py`, in or under
`build_name_map`, called from `prepare_loading`, called from
`GGUFModelLoader.load_model` (`loader.py:103` → `loader.py:89`). Line numbers
shift attempt to attempt only because the adapter file itself was being
patched between runs — `prepare_loading`'s call to `build_name_map` moves from
line 310 (attempt 1) to 316 (attempt 2) to 322 (attempt 3) as lines were added
above it.

**Attempt 1** (`gguf.log:59-61`):

```
File "vllm_gguf_plugin/weights_adapter/default.py", line 150, in build_name_map
    raise RuntimeError(f"Unknown gguf model_type: {model_type}")
RuntimeError: Unknown gguf model_type: qwen3_5
```

`build_name_map` scans `gguf.MODEL_ARCH_NAMES` for a value equal to HF's
`model_type` string. The GGUF's own `general.architecture` field spells it
`qwen35` (read from the file's metadata directly), while HF's `AutoConfig` spells
the same family `qwen3_5` — an underscore the GGUF's architecture tag doesn't
carry. Patched with a five-line alias, in the same shape the plugin already
hard-codes for `minimax_m2` → `minimax-m2` elsewhere in the same function.

**Attempt 2** (`gguf2.log:59-68`):

```
File "vllm_gguf_plugin/weights_adapter/default.py", line 163, in build_name_map
    mm_proj_arch, config.vision_config.num_hidden_layers
                  ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
File "transformers/configuration_utils.py", line 482, in __getattribute__
    return super().__getattribute__(key)
File "transformers/integrations/heterogeneity/configuration_utils.py", line 312, in __getattribute__
    return super().__getattribute__(key)
AttributeError: 'Qwen3_5VisionConfig' object has no attribute 'num_hidden_layers'
```

The adapter decides `is_multimodal` purely from whether the HF config object
carries a `vision_config` attribute, and the HF config resolved for this
checkpoint (`dbirks/Qwen3.8-27B-W4A16-AutoRound`'s tokenizer/config pairing) is
the VL variant, so the branch fires. This one had direct evidence available
against it: the GGUF's own tensor list has 866 entries — 863 `blk.*`, plus
`token_embd`, `output`, `output_norm` — with zero `v.*`, `vision`, or `mmproj`
entries. That enumeration was re-read from the GGUF itself while writing this
file, not carried over from the trial's notes. The GGUF is genuinely
text-only, so the fix — forcing `is_multimodal = False` — was a correction to
a wrong classification, not a workaround around a real one.

**Attempt 3** (`gguf3.log:59-80`):

```
File "vllm_gguf_plugin/weights_adapter/default.py", line 175, in build_name_map
    dummy_model = AutoModelForCausalLM.from_config(
File "transformers/models/qwen3_5/modeling_qwen3_5.py", line 1134, in __init__
    self.embed_tokens = nn.Embedding(config.vocab_size, config.hidden_size, config.pad_token_id)
                                     ^^^^^^^^^^^^^^^^^
AttributeError: 'Qwen3_5Config' object has no attribute 'vocab_size'
```

The adapter builds a dummy HF model from a flat text config to enumerate
expected parameter names; this architecture's HF config nests the text
parameters under `text_config` rather than exposing them at the top level, so
`config.vocab_size` (and by the same shape, everything else `Qwen3_5TextModel`
expects flat) doesn't exist where the adapter looks for it.

## Why it was stopped at three, not patched further

The pattern across attempts 2 and 3 is the same fault, not two different
ones: the adapter is written assuming a flat, text-only HF config, and this
architecture's real config is nested and carries a VL variant even for the
text-only checkpoint. That makes this an unsupported architecture in the
plugin, not a small number of missing dictionary entries — the plugin's own
README says as much: "A model appearing in vLLM's general supported-model list
does not by itself guarantee GGUF compatibility." Nothing in the three
tracebacks suggested attempt 4 would be the last one.

More decisive than the pattern: the experiment's entire value was as a
trustworthy one-variable control. Weights loaded through three self-authored
patches to a third-party adapter are not evidence anyone should accept about
whether quantization explains the verbosity gap — a fourth or fifth patch
would only extend that problem, not fix it.

## Correction to earlier analysis in this same session

During the attempt it was stated twice that the GGUF carries no MTP tensors,
based on grepping tensor names for the literal string `mtp`. **That was
wrong**, and belongs in the record as the error it was: GGUF names the module
`nextn`, not `mtp`. The file carries
`blk.64.nextn.{eh_proj,enorm,hnorm,shared_head_norm}` plus a
`qwen35.nextn_predict_layers` metadata field spanning 65 `blk` indices
(0–64), read directly from the file with `gguf.GGUFReader`. So
llama.cpp's `--spec-type draft-mtp` self-speculation does draw real tensors
from this GGUF; a negative grep against `mtp` was evidence about the search
term, not about the artifact.

## Provenance of the figures

The three failure signatures, their file:line references, and the launch
configuration are quoted from the three server logs (`gguf.log`, `gguf2.log`,
`gguf3.log`). Every claim about the GGUF's contents — the 866-tensor total,
the 863 `blk.*` plus `token_embd`/`output`/`output_norm` breakdown, the zero
count for `v.*`/vision/mmproj, the `blk.64.nextn.*` set, and
`qwen35.nextn_predict_layers` — was read directly from the file with
`gguf.GGUFReader` and re-confirmed after the trial closed.

One caution for anyone extending this record: an earlier draft cited a
`run-llm-baseline.sh` header comment as independent corroboration of the
`nextn` naming. It is not independent. That file is a working copy of
`/root/run-llm.sh` created during this same session's llama.cpp tuning sweep,
minutes before, and its header was written from the same investigation. The
`nextn` finding stands on the direct GGUF read alone, which is why the citation
was removed rather than kept as a second source.

## Cleanup performed

- `weights_adapter/default.py` was restored from a `.orig` copy taken before
  the first edit.
- `vllm-gguf-plugin` and `gguf` were both uninstalled from
  `/root/qwen-serving/venv`, returning that environment to its pre-trial
  state.
- Nothing under `/root/nous` was touched at any point.
- Production vLLM (serving the W4A16 AutoRound checkpoint, per
  `VLLM_TRIAL_2026-08-17.md`) was restarted and verified afterward: harness
  status `ok`, worker alive, zero crashes, and a live chat turn answered in
  5.3 s. Total production downtime across the trial was about 12 minutes.

## What remains open

The verbosity question this trial was meant to settle is **still
unmeasured**. The quantization explanation stands only by elimination, exactly
as it did before this trial started. A clean one-variable control needs one of:

- GGUF support for this architecture (nested `text_config`, VL-shaped base
  config even on a text-only checkpoint) landing in a later
  `vllm-gguf-plugin` release — the plugin repo is two weeks old as of this
  trial and evidently still moving, so this is not a closed door; or
- Blackwell hardware, since NVFP4 was separately ruled out for this box: on
  this card's SM 8.6, vLLM falls back to weight-only Marlin regardless, and
  the NVFP4 checkpoint's 21.0 GiB of weights leaves essentially no headroom
  inside the 21.6 GiB budget this deployment runs under in any case.

No further attempt at the GGUF-on-vLLM path is recommended until the plugin
itself gains support for this architecture's config shape — the fault is in
the plugin's assumptions, not in anything this deployment's checkpoint or
launch flags could route around.
