"""Live-session harvesting for the LoRA output-shape adapter.

Governed by docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md (ratified
2026-07-23). This package imports harness read-only and never imports the
training/GPU stack (unsloth/peft/trl/torch). The harness never imports it.
"""

from training.harvest.capture import (
    CaptureResult,
    capture_control,
    capture_decision,
    capture_extraction,
    capture_plan,
    capture_relevance,
)
from training.harvest.consent import ConsentSet, load_consents, set_consent
from training.harvest.exclusions import ExclusionSet, append_exclusion, load_exclusions
from training.harvest.labeling import (
    LabeledExample,
    draft_with_stronger_labeler,
    label_example,
    mine_failures,
    stronger_labeler_review_sample,
)
from training.harvest.ner import LocalNERClient, NERUnavailableError, process_with_ner
from training.harvest.pipeline import HarvestReport, harvest_current_database
from training.harvest.reader import (
    HarvestConsentRequiredError,
    HarvestedTurn,
    read_opt_in_sessions,
    user_turns,
)
from training.harvest.redact import HarvestOutcome, process, sensitive_tier
from training.harvest.source import SourcedInput, SourceReport, source_opt_in_inputs
from training.harvest.writer import CorpusWriter

__all__ = [
    "CaptureResult",
    "ConsentSet",
    "CorpusWriter",
    "ExclusionSet",
    "HarvestOutcome",
    "HarvestReport",
    "HarvestConsentRequiredError",
    "HarvestedTurn",
    "LabeledExample",
    "LocalNERClient",
    "NERUnavailableError",
    "SourceReport",
    "SourcedInput",
    "append_exclusion",
    "capture_control",
    "capture_decision",
    "capture_extraction",
    "capture_plan",
    "capture_relevance",
    "draft_with_stronger_labeler",
    "label_example",
    "load_exclusions",
    "load_consents",
    "mine_failures",
    "harvest_current_database",
    "process",
    "process_with_ner",
    "read_opt_in_sessions",
    "sensitive_tier",
    "stronger_labeler_review_sample",
    "source_opt_in_inputs",
    "set_consent",
    "user_turns",
]
