"""Live-session harvesting for the LoRA output-shape adapter.

Governed by docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md (ratified
2026-07-23). This package imports harness read-only and never imports the
training/GPU stack (unsloth/peft/trl/torch). The harness never imports it.
"""

from training.harvest.capture import CaptureResult, capture_extraction, capture_relevance
from training.harvest.reader import HarvestedTurn, read_opt_in_sessions, user_turns
from training.harvest.redact import HarvestOutcome, process, sensitive_tier

__all__ = [
    "CaptureResult",
    "HarvestOutcome",
    "HarvestedTurn",
    "capture_extraction",
    "capture_relevance",
    "process",
    "read_opt_in_sessions",
    "sensitive_tier",
    "user_turns",
]
