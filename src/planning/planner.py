"""Planning System - Phase 2 component (complex tier only)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from src.config import get_config

from .prompts import PLAN_SYSTEM, PLAN_USER


@dataclass
class PlanStep:
    id: int
    action: str
    depends_on: list[int] = field(default_factory=list)
    checkpoint: bool = True
    tool_required: str | None = None


@dataclass
class PlanResult:
    goal: str
    steps: list[PlanStep]
    requires_tools: bool = False


class Planner:
    """Generate structured execution plans for complex-tier requests.

    400-token cap, JSON output with checkpoint flags.
    Reuses the executive controller's 7B model instance.
    """

    def __init__(self):
        caps = get_config().section("token_caps")
        self._max_tokens = caps.get("plan", 400)
        latency = get_config().section("latency")
        self._timeout_ms = latency.get("plan_generation", 2500)

    def plan(self, task: str, context: str) -> PlanResult:
        """Generate structured plan. Returns PlanResult."""
        from src.executive.controller import get_executive

        executive = get_executive()
        model = executive._model

        user_prompt = PLAN_USER.format(
            task=task,
            context=context,
        )

        full_prompt = f"{PLAN_SYSTEM}\n\n{user_prompt}"

        start = time.monotonic()
        try:
            output = model(
                full_prompt,
                max_tokens=self._max_tokens,
                temperature=0.1,
                stop=["\n\n"],
                top_k=10,
                top_p=0.9,
            )
            elapsed_ms = (time.monotonic() - start) * 1000
            if elapsed_ms > self._timeout_ms:
                print(f"[WARN] Planning exceeded {self._timeout_ms}ms budget: {elapsed_ms:.0f}ms")

            result_text = output["choices"][0]["text"].strip()
            return self._parse_plan(result_text, task)

        except Exception as e:
            print(f"[ERROR] Plan generation failed: {e}")
            return PlanResult(
                goal=task,
                steps=[PlanStep(id=1, action=task, checkpoint=True)],
                requires_tools=False,
            )

    def _parse_plan(self, text: str, fallback_task: str) -> PlanResult:
        try:
            if "{" in text:
                text = text[text.index("{"):]
            if "}" not in text:
                text += "}"
            data = json.loads(text)

            steps = []
            for step_data in data.get("steps", []):
                steps.append(PlanStep(
                    id=step_data.get("id", len(steps) + 1),
                    action=step_data.get("action", ""),
                    depends_on=step_data.get("depends_on", []),
                    checkpoint=step_data.get("checkpoint", True),
                    tool_required=step_data.get("tool_required"),
                ))

            return PlanResult(
                goal=data.get("goal", fallback_task),
                steps=steps if steps else [PlanStep(id=1, action=fallback_task, checkpoint=True)],
                requires_tools=data.get("requires_tools", False),
            )

        except (json.JSONDecodeError, KeyError):
            return PlanResult(
                goal=fallback_task,
                steps=[PlanStep(id=1, action=fallback_task, checkpoint=True)],
                requires_tools=False,
            )

    def to_json(self, plan: PlanResult) -> str:
        """Serialize PlanResult to JSON string for context injection."""
        return json.dumps({
            "goal": plan.goal,
            "steps": [
                {
                    "id": s.id,
                    "action": s.action,
                    "depends_on": s.depends_on,
                    "checkpoint": s.checkpoint,
                    "tool_required": s.tool_required,
                }
                for s in plan.steps
            ],
            "requires_tools": plan.requires_tools,
        })


planner: Planner | None = None


def get_planner() -> Planner:
    global planner
    if planner is None:
        planner = Planner()
    return planner
