"""Reflection / Self-Evaluation System - Phase 2 component."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from llama_cpp import Llama

from src.config import get_config


@dataclass
class EvaluationResult:
    passed: bool
    confidence: float
    critique: str
    checklist_results: list[bool]


@dataclass
class ReflectionResult:
    final_response: str
    transparency_note: str
    cycles_used: int
    passed: bool


class ReflectionEvaluator:
    """Self-evaluation via checklist on a dedicated 7B model.

    Uses a separate 7B model for critique to avoid context contamination
    with the primary reasoning model's output.
    """

    def __init__(self):
        config = get_config().section("models.reflection")
        self._model = Llama(
            model_path=config["path"],
            n_gpu_layers=config.get("n_gpu_layers", 0),
            n_ctx=config.get("n_ctx", 4096),
            n_threads=config.get("n_threads", 8),
            verbose=False,
        )
        self._max_cycles = get_config().get("reflection.max_revision_cycles", 2)
        self._pass_confidence = get_config().get("reflection.pass_confidence", 0.8)
        self._budget_multiplier = get_config().get("reflection.revision_budget_multiplier", 2)
        caps = get_config().section("token_caps")
        self._max_tokens = caps.get("reflection", 300)
        latency = get_config().section("latency")
        self._timeout_ms = latency.get("reflection", 5000)

    def evaluate(
        self,
        response: str,
        context: str,
        plan: str | None = None,
        tier: str = "standard",
    ) -> EvaluationResult:
        """Evaluate response against checklist. Returns EvaluationResult."""
        checklist = self._build_checklist(tier, plan)
        system_prompt = self._build_system_prompt(checklist)
        user_prompt = self._build_user_prompt(response, context, plan)

        start = time.monotonic()
        try:
            output = self._model(
                f"{system_prompt}\n\n{user_prompt}",
                max_tokens=self._max_tokens,
                temperature=0.1,
                stop=["\n\n"],
                top_k=10,
                top_p=0.9,
            )
            elapsed_ms = (time.monotonic() - start) * 1000
            if elapsed_ms > self._timeout_ms:
                print(f"[WARN] Reflection exceeded {self._timeout_ms}ms budget: {elapsed_ms:.0f}ms")

            result_text = output["choices"][0]["text"].strip()
            return self._parse_evaluation(result_text)

        except Exception as e:
            print(f"[ERROR] Reflection evaluation failed: {e}. Defaulting to pass.")
            return EvaluationResult(
                passed=True,
                confidence=0.5,
                critique=f"Evaluation failed: {e}",
                checklist_results=[],
            )

    def revision_loop(
        self,
        draft: str,
        context: str,
        plan: str | None,
        tier: str,
        reasoning_model: any,
        draft_start_time: float,
        base_latency_ms: float,
    ) -> ReflectionResult:
        """Run evaluation + revision loop with wall-clock budget.

        Returns the best response found, a transparency note if applicable,
        and the number of cycles consumed.
        """
        if tier == "simple":
            return ReflectionResult(
                final_response=draft,
                transparency_note="",
                cycles_used=0,
                passed=True,
            )

        budget_ms = base_latency_ms * self._budget_multiplier
        best_response = draft
        cycles_used = 0

        for cycle in range(self._max_cycles):
            elapsed_ms = (time.monotonic() - draft_start_time) * 1000
            if elapsed_ms >= budget_ms:
                return ReflectionResult(
                    final_response=best_response,
                    transparency_note=(
                        "Note: this response may be incomplete — "
                        "the system ran out of revision budget to fully verify the output."
                    ),
                    cycles_used=cycles_used,
                    passed=False,
                )

            eval_result = self.evaluate(draft, context, plan, tier)
            cycles_used += 1

            if eval_result.passed and eval_result.confidence >= self._pass_confidence:
                return ReflectionResult(
                    final_response=draft,
                    transparency_note="",
                    cycles_used=cycles_used,
                    passed=True,
                )

            if eval_result.confidence > self._pass_confidence:
                best_response = draft

            revision_prompt = self._build_revision_prompt(
                context, plan, draft, eval_result.critique, tier
            )

            try:
                revised, _ = reasoning_model.generate(revision_prompt, tier=tier, temperature=0.5)
                if revised:
                    draft = revised
                    if eval_result.confidence > self._pass_confidence:
                        best_response = draft
            except Exception as e:
                print(f"[ERROR] Revision cycle {cycle + 1} failed: {e}")
                break

        if cycles_used > 0:
            final_eval = self.evaluate(best_response, context, plan, tier)
            if final_eval.passed and final_eval.confidence >= self._pass_confidence:
                return ReflectionResult(
                    final_response=best_response,
                    transparency_note="",
                    cycles_used=cycles_used,
                    passed=True,
                )

        return ReflectionResult(
            final_response=best_response,
            transparency_note=(
                "Note: this response may be incomplete — "
                f"the system was unable to fully verify: {final_eval.critique}. "
                "Please review before relying on this output."
            ),
            cycles_used=cycles_used,
            passed=False,
        )

    def _build_checklist(self, tier: str, plan: str | None) -> list[str]:
        checklist = [
            "Does the response contradict any retrieved memory?",
            "Are all stated facts consistent with known context?",
            "Is the response complete relative to the user's request?",
            "Does the response stay within the stated scope?",
        ]
        if tier == "complex" and plan:
            checklist.insert(0, "Does the response complete all plan steps?")
        return checklist

    def _build_system_prompt(self, checklist: list[str]) -> str:
        checklist_text = "\n".join(f"  {i+1}. {check}" for i, check in enumerate(checklist))
        return (
            "You are evaluating a response for quality and completeness.\n"
            "Check each item below and respond with ONLY a JSON object:\n"
            "{\n"
            '  "passed": true or false,\n'
            '  "confidence": 0.0 to 1.0,\n'
            '  "critique": "specific issues found, or empty string if none",\n'
            '  "checklist_results": [true/false for each check]\n'
            "}\n\n"
            "Checklist:\n"
            f"{checklist_text}"
        )

    def _build_user_prompt(
        self, response: str, context: str, plan: str | None
    ) -> str:
        parts = [f"Context:\n{context}"]
        if plan:
            parts.append(f"Plan:\n{plan}")
        parts.append(f"Response to evaluate:\n{response}")
        return "\n\n".join(parts)

    def _build_revision_prompt(
        self,
        context: str,
        plan: str | None,
        draft: str,
        critique: str,
        tier: str,
    ) -> str:
        caps = get_config().section("token_caps")
        output_cap = caps.get(f"reasoning_{tier}", caps.get("reasoning_standard", 800))

        parts = [
            "[SYSTEM]",
            "You are revising your previous response based on critique feedback.",
            f"Your response must not exceed {output_cap} tokens.",
            "",
            f"[CONTEXT]\n{context}",
        ]
        if plan:
            parts.append(f"[PLAN]\n{plan}")
        parts.extend([
            f"[CRITIQUE]\n{critique}",
            f"[PREVIOUS DRAFT]\n{draft}",
            "[INSTRUCTION]\nRevise your response to address all issues in the critique. "
            "Return only the revised response.",
        ])
        return "\n".join(parts)

    def _parse_evaluation(self, text: str) -> EvaluationResult:
        try:
            if "{" in text:
                text = text[text.index("{"):]
            if "}" not in text:
                text += "}"
            data = json.loads(text)
            return EvaluationResult(
                passed=data.get("passed", True),
                confidence=data.get("confidence", 0.5),
                critique=data.get("critique", ""),
                checklist_results=data.get("checklist_results", []),
            )
        except (json.JSONDecodeError, KeyError):
            return EvaluationResult(
                passed=True,
                confidence=0.5,
                critique=f"Failed to parse evaluation: {text[:100]}",
                checklist_results=[],
            )


reflection_evaluator: ReflectionEvaluator | None = None


def get_reflection() -> ReflectionEvaluator:
    global reflection_evaluator
    if reflection_evaluator is None:
        reflection_evaluator = ReflectionEvaluator()
    return reflection_evaluator
