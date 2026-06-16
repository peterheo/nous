"""Context assembly: compose working memory with token budget enforcement."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import tiktoken

from src.config import get_config
from src.memory.retriever import MemoryChunk


@dataclass
class ContextPackage:
    system_prompt: str = ""
    session_goal: str = ""
    session_turn: int = 0
    task_description: str = ""
    tier: str = "standard"
    plan: str = ""
    graph: str = ""
    memories: list[MemoryChunk] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    user_message: str = ""
    output_cap: int = 800

    def build(self) -> str:
        sections = []

        sections.append(f"[SYSTEM]\nYou are a reasoning agent. You receive a structured context package. "
                        f"Reason only from what is provided. Do not call tools. "
                        f"Do not ask for more information. "
                        f"Your response must not exceed {self.output_cap} tokens.")

        if self.session_goal or self.session_turn:
            sections.append(f"[SESSION]\nGoal: {self.session_goal}\nTurn: {self.session_turn}")

        task_section = f"[CONTEXT PACKAGE]\nTask: {self.task_description}\nTier: {self.tier}"
        if self.plan and self.tier == "complex":
            task_section += f"\nPlan: {self.plan}"
        if self.graph:
            task_section += f"\nGraph: {self.graph}"

        if self.memories:
            memory_lines = []
            for i, m in enumerate(self.memories, 1):
                memory_lines.append(f"  [{i}] {m.content}")
            task_section += "\nMemories:\n" + "\n".join(memory_lines)
        else:
            task_section += "\nMemories:\n  No relevant history found for this query."

        if self.tool_results:
            task_section += "\nTool Results:" + json.dumps(self.tool_results, indent=2)

        if self.skills:
            task_section += f"\nSkills: {', '.join(self.skills)}"

        sections.append(task_section)
        sections.append(f"[USER MESSAGE]\n{self.user_message}")

        return "\n\n".join(sections)

    def count_tokens(self) -> int:
        text = self.build()
        try:
            enc = tiktoken.get_encoding("cl100k_base")
            return len(enc.encode(text))
        except Exception:
            return len(text) // 4

    def trim_to_budget(self, hard_ceiling: int | None = None) -> "ContextPackage":
        config = get_config().section("working_memory")
        ceiling = hard_ceiling or config.get("hard_ceiling", 6000)
        memory_budget = config.get("memories", 2000)

        current = self.count_tokens()
        if current <= ceiling:
            return self

        trimmed = ContextPackage(
            system_prompt=self.system_prompt,
            session_goal=self.session_goal,
            session_turn=self.session_turn,
            task_description=self.task_description,
            tier=self.tier,
            plan=self.plan,
            graph=self.graph,
            memories=sorted(self.memories, key=lambda m: m.score, reverse=True),
            tool_results=self.tool_results,
            skills=self.skills,
            user_message=self.user_message,
            output_cap=self.output_cap,
        )

        while trimmed.count_tokens() > ceiling and len(trimmed.memories) > 1:
            trimmed.memories.pop()

        return trimmed


import json
