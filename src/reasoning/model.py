"""Primary reasoning model wrapper."""

from __future__ import annotations

import time

from llama_cpp import Llama

from src.config import get_config


class ReasoningModel:
    """27B primary reasoning model with output cap enforcement."""

    def __init__(self):
        config = get_config().section("models.reasoning")
        self._model = Llama(
            model_path=config["path"],
            n_gpu_layers=config.get("n_gpu_layers", -1),
            n_ctx=config.get("n_ctx", 8192),
            n_threads=config.get("n_threads", 8),
            verbose=False,
        )
        self._caps = get_config().section("token_caps")
        self._latency = get_config().section("latency")

    def generate(self, prompt: str, tier: str = "standard",
                 temperature: float = 0.7) -> tuple[str, int]:
        cap_key = f"reasoning_{tier}"
        max_tokens = self._caps.get(cap_key, self._caps.get("reasoning_standard", 800))
        latency_budget = self._latency.get(cap_key, self._latency.get("reasoning_standard", 18000))

        start = time.monotonic()
        try:
            output = self._model(
                prompt,
                max_tokens=max_tokens,
                temperature=temperature,
                top_k=40,
                top_p=0.9,
                repeat_penalty=1.1,
            )
            text = output["choices"][0]["text"].strip()
            elapsed_ms = (time.monotonic() - start) * 1000

            if not text:
                output2 = self._model(
                    prompt,
                    max_tokens=max_tokens,
                    temperature=temperature * 0.7,
                    top_k=40,
                    top_p=0.9,
                )
                text = output2["choices"][0]["text"].strip()

            if elapsed_ms > latency_budget:
                print(f"[WARN] Reasoning exceeded {latency_budget}ms budget: {elapsed_ms:.0f}ms")

            return text, max_tokens

        except Exception as e:
            print(f"[ERROR] Reasoning generation failed: {e}")
            return "", 0


reasoning_model: ReasoningModel | None = None


def get_reasoning_model() -> ReasoningModel:
    global reasoning_model
    if reasoning_model is None:
        reasoning_model = ReasoningModel()
    return reasoning_model
