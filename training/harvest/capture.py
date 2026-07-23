"""Real-assembly capture: turn a harvested user turn into an authentic training
input, redacted per §3.

Governed by docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md §3 step 2. The
whole point is fidelity WITHOUT drift: the training input is built by the same
harness assembly the model sees at inference (`build_extraction_messages`), so
this module must never re-hardcode that format.

Order (matches §3): redact the user-derived content FIRST (sensitive-exclude ->
secret-drop -> abstract), then wrap the abstracted content in the pristine,
harness-authored assembly. For extraction the user turn is the only
user-derived part, so redact-then-assemble fully covers the example. Call sites
that embed user data INTO the system/context (control/plan/decision/relevance)
must redact those embedded parts too and are staged separately.
"""

from __future__ import annotations

from dataclasses import dataclass

from harness.llm.client import Message
from harness.memory.extraction import build_extraction_messages
from harness.router.rules import is_transient_smalltalk
from training.harvest.redact import process


@dataclass(frozen=True, slots=True)
class CaptureResult:
    """Outcome of capturing one turn for one call site.

    ``messages`` is the redacted, authentic-assembly INPUT side only. The target
    (the corrected ideal output) is produced by the later labeling stage, never
    by the failing production model.
    """

    kept: bool
    reason: str  # "" when kept; else "smalltalk" | "sensitive:<cat>" | "secret:<pattern>"
    call_site: str
    messages: list[Message] | None
    abstractions: int


def capture_extraction(user_content: str, *, source_kind: str = "session") -> CaptureResult:
    """Capture an extraction training input from one harvested user turn.

    Mirrors the real extractor's smalltalk skip (those turns never reach the
    model, so there is no inference example to match), then applies §3 and wraps
    the abstracted content in the genuine ``build_extraction_messages`` shape.
    """
    if is_transient_smalltalk(user_content):
        return CaptureResult(False, "smalltalk", "extraction", None, 0)
    outcome = process(user_content)
    if not outcome.kept:
        return CaptureResult(False, outcome.reason, "extraction", None, 0)
    messages = build_extraction_messages(outcome.content, source_kind=source_kind)
    return CaptureResult(True, "", "extraction", messages, outcome.abstractions)
