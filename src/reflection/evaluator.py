"""Reflection / Self-Evaluation System - Phase 2 component."""

from __future__ import annotations

from src.config import get_config


class ReflectionEvaluator:
    """Self-evaluation via checklist on the primary reasoning model.

    Phase 1-2: Uses same 27B model with self-eval prompt.
    Phase 3+: Dedicated 7B critique model if false negative rate > 15%.
    """

    def __init__(self):
        self._max_cycles = get_config().get("reflection.max_revision_cycles", 2)
        self._pass_confidence = get_config().get("reflection.pass_confidence", 0.8)

    def evaluate(self, response: str, context: str, plan: str | None = None) -> tuple[bool, str]:
        """Evaluate response against checklist. Returns (passed, critique)."""
        checklist = [
            "Does the response complete all plan steps?",
            "Does the response contradict any retrieved memory?",
            "Are all stated facts consistent with known context?",
            "Is the response complete relative to the user's request?",
            "Does the response stay within the stated scope?",
        ]
        # Phase 2: implement self-eval prompt injection
        return True, "Self-evaluation not yet implemented (Phase 2)"


reflection_evaluator: ReflectionEvaluator | None = None


def get_reflection() -> ReflectionEvaluator:
    global reflection_evaluator
    if reflection_evaluator is None:
        reflection_evaluator = ReflectionEvaluator()
    return reflection_evaluator
