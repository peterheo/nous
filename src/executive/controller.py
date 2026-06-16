"""Executive Controller - request classification and tier routing."""

import json
import time
from dataclasses import dataclass, field
from typing import Any

from llama_cpp import Llama

from src.config import get_config
from src.session.models import SessionState
from .prompts import CLASSIFICATION_SYSTEM, CLASSIFICATION_USER


@dataclass
class ClassificationResult:
    tier: str = "standard"
    task_type: str = "other"
    required_skill_domains: list[str] = field(default_factory=list)
    memory_query: str = ""
    tool_hints: list[str] = field(default_factory=list)
    goal_update: str | None = None
    reasoning: str = ""


class ExecutiveController:
    """7B model-based request classifier and pipeline orchestrator."""

    def __init__(self):
        config = get_config().section("models.executive")
        self._model = Llama(
            model_path=config["path"],
            n_gpu_layers=config.get("n_gpu_layers", 0),
            n_ctx=config.get("n_ctx", 4096),
            n_threads=config.get("n_threads", 8),
            verbose=False,
        )
        caps = get_config().section("token_caps")
        self._max_tokens = caps.get("executive", 150)
        latency = get_config().section("latency")
        self._timeout_ms = latency.get("executive_classification", 1500)

    def classify(self, user_message: str, session_state: SessionState) -> ClassificationResult:
        turn_summaries = "\n".join(
            f"  Turn {t.turn}: {t.summary} ({t.tier})" for t in session_state.turn_history[-5:]
        ) if session_state.turn_history else "  (no prior turns)"

        prompt = CLASSIFICATION_USER.format(
            active_goal=session_state.active_goal or "(no active goal)",
            turn_count=session_state.turn_count,
            turn_history=turn_summaries,
            user_message=user_message,
        )

        full_prompt = f"{CLASSIFICATION_SYSTEM}\n\n{prompt}"

        start = time.monotonic()
        try:
            output = self._model(
                full_prompt,
                max_tokens=self._max_tokens,
                temperature=0.1,
                stop=["}"],
                top_k=10,
                top_p=0.9,
            )
            elapsed_ms = (time.monotonic() - start) * 1000
            if elapsed_ms > self._timeout_ms:
                print(f"[WARN] Executive classification exceeded {self._timeout_ms}ms budget: {elapsed_ms:.0f}ms")

            result_text = output["choices"][0]["text"].strip()
            return self._parse_result(result_text)

        except Exception as e:
            print(f"[ERROR] Executive classification failed: {e}. Defaulting to standard tier.")
            return ClassificationResult()

    def _parse_result(self, text: str) -> ClassificationResult:
        try:
            if "{" in text:
                text = text[text.index("{"):]
            if "}" not in text:
                text += "}"
            data = json.loads(text)
            return ClassificationResult(
                tier=data.get("tier", "standard"),
                task_type=data.get("task_type", "other"),
                required_skill_domains=data.get("required_skill_domains", []),
                memory_query=data.get("memory_query", ""),
                tool_hints=data.get("tool_hints", []),
                goal_update=data.get("goal_update"),
                reasoning=data.get("reasoning", ""),
            )
        except (json.JSONDecodeError, KeyError):
            return ClassificationResult()


executive_controller: ExecutiveController | None = None


def get_executive() -> ExecutiveController:
    global executive_controller
    if executive_controller is None:
        executive_controller = ExecutiveController()
    return executive_controller
