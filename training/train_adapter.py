"""Stub: train a detachable LoRA output-shape adapter with Unsloth.

Ratified but unbuilt (see ../docs/design/DESIGN_LORA_ADAPTER_TUNING.md and the
DECISIONS.md entry of 2026-07-23). This is a skeleton that names the intended
steps; it is NOT wired up and is NOT part of the harness. It must never be
imported from harness/, and its dependencies live only in this sibling tool.

Fill in the TODOs against the isolated GPU environment in requirements.txt.
Tune for output SHAPE only (schema fidelity, house tone, temporal discipline).
Live examples require the mandatory harvest pipeline; never train on verbatim
user knowledge, and NEVER merge the adapter into the base.
"""

from __future__ import annotations

import json
from pathlib import Path

from training.harvest.writer import validate_published_record

# Base model must match the GGUF that llama-gen.service serves on peter-sys,
# so the adapter overlays the exact base it was trained against.
BASE_MODEL = "TODO: HF repo/path of the base generation model"
DATASET_PATH = Path(__file__).parent / "data"
OUTPUT_DIR = Path(__file__).parent / "out"

# LoRA hyperparameters — conservative starting point; a shape adapter should be
# small. Tune against the §5 acceptance gate, not by eyeballing loss.
LORA_RANK = 16
LORA_ALPHA = 16
LORA_DROPOUT = 0.0

# LoRA target modules — deliberately restricted to the standard attention and
# FFN linear projections. The DeltaNet (linear-attention) projections are
# EXCLUDED on purpose: llama.cpp's Qwen3.6 arch class is not confirmed to map
# those tensor names, and convert_lora_to_gguf.py SILENTLY SKIPS any adapter
# tensor it cannot map (filter_tensors() -> None -> `continue`, no error). A
# DeltaNet-targeted adapter would convert "successfully" while quietly dropping
# those deltas. The architecture is `...->FFN` in every block, so FFN-targeted
# LoRA already covers all layers — ample for an output-SHAPE adapter. Do not
# add DeltaNet projection names here without first proving llama.cpp maps them
# (see convert_and_serve.md step 3: tensor-count assertion).
TARGET_MODULES = [
    "q_proj",
    "k_proj",
    "v_proj",
    "o_proj",
    "gate_proj",
    "up_proj",
    "down_proj",
]


def load_shape_dataset(path: Path) -> object:
    """Load writer-validated synthetic and privacy-gated harvested examples."""
    train: list[dict] = []
    validation: list[dict] = []
    seen: set[str] = set()
    sources = {
        *path.glob("shape_*.jsonl"),
        *(
            source
            for source in path.glob("harvested*.jsonl")
            if not source.name.endswith(".audit.jsonl")
        ),
    }
    for source in sorted(sources):
        for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                validate_published_record(record)
            except (json.JSONDecodeError, TypeError, ValueError) as error:
                raise ValueError(f"{source}:{number}: invalid training record: {error}") from error
            example_id = str(record.get("id", ""))
            if not example_id or example_id in seen:
                raise ValueError(f"{source}:{number}: missing or duplicate example id")
            seen.add(example_id)
            destination = validation if record["split"] == "validation" else train
            destination.append(record)
    if not train or not validation:
        raise ValueError("dataset must contain non-empty train and validation splits")
    return {"train": train, "validation": validation}


def train() -> None:
    """Train the LoRA adapter. Output stays a separate adapter — never merged."""
    # from unsloth import FastLanguageModel  # noqa: ERA001 (import inside the sibling env)
    #
    # Load 4-bit (QLoRA) — bf16 LoRA of the 27B needs ~56GB and will NOT fit a
    # 24GB 3090. QLoRA is mandatory here; expect batch 1 + grad accumulation,
    # gradient checkpointing, and short sequence lengths.
    # model, tokenizer = FastLanguageModel.from_pretrained(
    #     BASE_MODEL, load_in_4bit=True, ...
    # )
    # Text path only — freeze the vision tower; the adapter and served GGUF only
    # care about the language model.
    # model = FastLanguageModel.get_peft_model(
    #     model, r=LORA_RANK, lora_alpha=LORA_ALPHA, lora_dropout=LORA_DROPOUT,
    #     target_modules=TARGET_MODULES, ...
    # )
    # dataset = load_shape_dataset(DATASET_PATH)
    # ... SFTTrainer(...).train() ...
    # model.save_pretrained(OUTPUT_DIR)  # PEFT adapter only; DO NOT merge_and_unload()
    raise NotImplementedError(
        "Stub. Implement against requirements.txt in an isolated GPU env; "
        f"base={BASE_MODEL}, out={OUTPUT_DIR}. Save the adapter — never merge it."
    )


if __name__ == "__main__":
    train()
