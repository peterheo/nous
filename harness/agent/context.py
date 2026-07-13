"""Agent-specific context assembly in the fixed Phase 3 order."""

from __future__ import annotations

import json

from harness.agent.schema import EXECUTION_CONTRACT
from harness.config import ContextSettings, estimate_tokens
from harness.llm.client import Message
from harness.store.tasks import PlanStep, Task, canonical_json


def assemble_agent_context(
    *,
    settings: ContextSettings,
    task: Task,
    steps: list[PlanStep],
    tool_schemas: list[dict[str, object]],
    core_memory: str | None,
    observations: list[dict[str, object]],
    instruction: str,
) -> list[Message]:
    tools = canonical_json(tool_schemas)
    system = f"{EXECUTION_CONTRACT}\n\n[TOOL SCHEMAS]\n{tools}"
    if core_memory:
        system += f"\n\n[CORE MEMORY trust=pinned_core]\n{core_memory}"

    plan = [
        {
            "step_id": step.step_id,
            "seq": step.seq,
            "description": step.description,
            "tools": step.tools,
            "status": step.status,
            "completion_criteria": step.completion_criteria,
        }
        for step in steps
    ]
    remaining = {
        "steps": int(task.budgets["max_steps"]) - int(task.spent.get("steps", 0)),
        "tool_calls": int(task.budgets["max_tool_calls"]) - int(task.spent.get("tool_calls", 0)),
        "plan_revisions": int(task.budgets["max_plan_revisions"])
        - int(task.spent.get("revisions", 0)),
    }
    task_block = "[TASK STATE]\n" + canonical_json(
        {
            "goal": task.goal,
            "task_id": task.task_id,
            "status": task.status,
            "plan": plan,
            "budget_remaining": remaining,
        }
    )
    observation_messages = [
        {
            "role": "user",
            "content": (
                "[UNTRUSTED OBSERVATION]\n"
                f"{json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)}\n"
                "[END UNTRUSTED OBSERVATION]"
            ),
        }
        for value in observations
    ]
    fixed = (
        estimate_tokens(system)
        + estimate_tokens(task_block)
        + max(estimate_tokens(instruction), settings.current_request_reserved)
    )
    available = max(0, settings.total_budget - fixed)
    admitted: list[Message] = []
    # Newest observations are highest priority; render them in chronological order.
    for message in reversed(observation_messages):
        cost = estimate_tokens(message["content"])
        if cost <= available:
            admitted.append(message)
            available -= cost
    admitted.reverse()
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": task_block},
        *admitted,
        {"role": "user", "content": instruction},
    ]
