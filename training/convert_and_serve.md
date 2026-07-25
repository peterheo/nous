# Convert and serve the LoRA adapter

Stub steps. See `../docs/design/DESIGN_LORA_ADAPTER_TUNING.md` §2–§3.

## 1. Convert PEFT adapter → GGUF (never merge)

```
python convert_lora_to_gguf.py --base <path-to-base-gguf> --outtype q8_0 out/
```

Produces a small `adapter.gguf`. The base GGUF is not touched. Do **not** use
any merge-then-convert path — llama.cpp Issue #7062 drops training data at
random on merge, and merging is irreversible.

## 2. Verify the conversion dropped nothing (critical)

`convert_lora_to_gguf.py` reuses the base model's arch class to remap each
adapter tensor, and it **silently skips** (`continue`, no error) any adapter
tensor whose base layer that class does not recognize. A clean exit is **not**
proof the adapter is complete — DeltaNet-layer targets can vanish here. So
assert, don't trust:

```
# count lora_A/lora_B pairs in the PEFT adapter...
python - <<'PY'
from safetensors import safe_open
n = sum(1 for k in safe_open("out/adapter_model.safetensors", "pt").keys()
        if "lora_A" in k or "lora_B" in k)
print("PEFT lora tensors:", n)
PY
# ...and count what landed in the GGUF; the two must match.
python -c "import gguf; r=gguf.GGUFReader('adapter.gguf'); \
print('GGUF lora tensors:', sum('lora' in t.name for t in r.tensors))"
```

Mismatch ⇒ tensors were silently dropped (almost certainly DeltaNet targets —
see `train_adapter.py` `TARGET_MODULES`, which excludes them for this reason).
Also check llama.cpp's load log: it reports how many adapter tensors it
applied; that count must match too. Run this whole check against a **10-step
throwaway train first**, before committing a full run on the 3090.

## 3. Serve on peter-sys (llama-gen.service)

Add to the `llama-server` invocation in the systemd unit:

```
--lora adapter.gguf --lora-init-without-apply
```

`--lora-init-without-apply` loads the adapter deferred; it applies on the first
relevant request. Multiple `--lora` flags are allowed.

## 4. Apply / scale at runtime (no restart)

```
POST /lora-adapters
[ { "id": 0, "scale": 1.0 } ]
```

Scale `0.0` fully detaches the adapter — this is the A/B lever for the §5
acceptance gate (compare 1.0 vs 0.0 on the same running server).

## 5. Gate before shipping

Do not land the MINOR version bump until the structured-output contract suite
passes at scale 1.0, the 0.0 A/B proves the adapter is the delta, and the
temporal-grounding regression holds under the adapter.

Sources: llama.cpp GGUF-my-LoRA (discussion #10123;
huggingface.co/blog/ngxson/gguf-my-lora); `convert_lora_to_gguf.py`;
Issue #7062.
