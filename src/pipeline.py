"""Main pipeline orchestrator - wires all components for request processing."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any

from src.config import get_config
from src.executive.controller import ClassificationResult
from src.memory.retriever import MemoryChunk
from src.observability.metrics import metrics
from src.observability.tracer import tracer
from src.reasoning.context import ContextPackage
from src.session.manager import session_manager
from src.session.models import SessionState


@dataclass
class PipelineResult:
    response: str
    session_id: str
    tier: str
    latency_ms: float
    tokens_used: int
    memories_injected: int = 0
    transparency_note: str = ""
    trace_id: str = ""


class Pipeline:
    """Orchestrates the full request lifecycle."""

    def __init__(self):
        self._executive = None
        self._retriever = None
        self._reasoning = None
        self._writer = None

    def _get_executive(self):
        if self._executive is None:
            from src.executive.controller import get_executive
            self._executive = get_executive()
        return self._executive

    def _get_retriever(self):
        if self._retriever is None:
            from src.memory.retriever import get_retriever
            self._retriever = get_retriever()
        return self._retriever

    def _get_reasoning(self):
        if self._reasoning is None:
            from src.reasoning.model import get_reasoning_model
            self._reasoning = get_reasoning_model()
        return self._reasoning

    def _get_writer(self):
        if self._writer is None:
            from src.memory.writer import get_memory_writer
            self._writer = get_memory_writer()
        return self._writer

    async def process(self, user_message: str, session_id: str | None = None) -> PipelineResult:
        overall_start = time.monotonic()
        trace_id = tracer.start_trace(session_id)

        try:
            return await self._run(user_message, session_id, trace_id, overall_start)
        except Exception as e:
            tracer.logger.error(json.dumps({
                "trace_id": trace_id,
                "stage": "pipeline_error",
                "error": str(e),
            }))
            raise

    async def _run(self, user_message: str, session_id: str | None,
                   trace_id: str, overall_start: float) -> PipelineResult:
        # Step 1: Load or create session
        with tracer.stage("session_load"):
            if session_id:
                session = session_manager.get_session(session_id)
            if not session:
                session = session_manager.create_session()
                session_id = session.session_id
            tracer.set_tier("unknown")

        # Step 2: Executive classification
        with tracer.stage("executive_classification"):
            classification = self._get_executive().classify(user_message, session)
            tier = classification.tier
            tracer.set_tier(tier)

            if classification.goal_update and classification.goal_update != session.active_goal:
                session_manager.update_goal(session_id, classification.goal_update)
                session.active_goal = classification.goal_update

        # Step 3: Parallel memory retrieval + skill classification
        with tracer.stage("parallel_retrieval_skills"):
            memories = self._get_retriever().retrieve(
                query=classification.memory_query,
                tier=tier,
                active_goal=session.active_goal,
            )

        # Step 4: Context assembly
        with tracer.stage("context_assembly"):
            caps = get_config().section("token_caps")
            output_cap = caps.get(f"reasoning_{tier}", caps.get("reasoning_standard", 800))

            context = ContextPackage(
                session_goal=session.active_goal,
                session_turn=session.turn_count,
                task_description=user_message,
                tier=tier,
                memories=memories,
                skills=classification.required_skill_domains,
                user_message=user_message,
                output_cap=output_cap,
            )
            context = context.trim_to_budget()
            prompt = context.build()

        # Step 5: Primary reasoning
        with tracer.stage("reasoning"):
            response, tokens_used = self._get_reasoning().generate(prompt, tier=tier)

        # Step 6: Update session
        with tracer.stage("session_update"):
            session.add_turn(
                summary=user_message[:100],
                tier=tier,
                tokens_used=tokens_used,
            )
            session_manager.update_session(session)

        # Step 7: Async memory write
        with tracer.stage("memory_write"):
            asyncio.create_task(self._get_writer().flush())

        total_ms = (time.monotonic() - overall_start) * 1000
        metrics.record_latency(tier, total_ms)

        return PipelineResult(
            response=response,
            session_id=session_id,
            tier=tier,
            latency_ms=round(total_ms, 1),
            tokens_used=tokens_used,
            memories_injected=len(memories),
            trace_id=trace_id,
        )
