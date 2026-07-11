"""Main pipeline orchestrator - wires all components for request processing."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass

from src.config import get_config
from src.observability.metrics import metrics
from src.observability.tracer import tracer
from src.reasoning.context import ContextPackage
from src.session.manager import session_manager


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
    reflection_cycles: int = 0
    plan_steps: int = 0
    thermal_downgraded: bool = False


class Pipeline:
    """Orchestrates the full request lifecycle."""

    def __init__(self):
        self._executive = None
        self._retriever = None
        self._reasoning = None
        self._writer = None
        self._planner = None
        self._reflection = None
        self._thermal = None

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

    def _get_planner(self):
        if self._planner is None:
            from src.planning.planner import get_planner
            self._planner = get_planner()
        return self._planner

    def _get_reflection(self):
        if self._reflection is None:
            from src.reflection.evaluator import get_reflection
            self._reflection = get_reflection()
        return self._reflection

    def _get_thermal(self):
        if self._thermal is None:
            from src.thermal.monitor import get_thermal_monitor
            self._thermal = get_thermal_monitor()
        return self._thermal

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

        # Step 5: Planning (complex tier only)
        plan_json = ""
        plan_steps_count = 0
        if tier == "complex":
            with tracer.stage("planning"):
                planner = self._get_planner()
                plan_result = planner.plan(user_message, context.build())
                plan_json = planner.to_json(plan_result)
                plan_steps_count = len(plan_result.steps)
                context.plan = plan_json
                context = context.trim_to_budget()

        # Step 6: Thermal check before reasoning
        thermal_downgraded = False
        final_output_cap = output_cap
        try:
            thermal = self._get_thermal()
            if thermal.is_warning():
                reduction = thermal.get_token_reduction()
                final_output_cap = max(output_cap - reduction, 200)
                tracer.logger.warning(json.dumps({
                    "trace_id": trace_id,
                    "stage": "thermal_warning",
                    "temp_c": thermal.get_state().temp_c,
                    "token_reduction": reduction,
                }))
            if thermal.should_downgrade() and tier == "complex":
                tier = "standard"
                caps = get_config().section("token_caps")
                final_output_cap = caps.get("reasoning_standard", 800)
                thermal_downgraded = True
                tracer.logger.warning(json.dumps({
                    "trace_id": trace_id,
                    "stage": "thermal_downgrade",
                    "from_tier": "complex",
                    "to_tier": "standard",
                    "temp_c": thermal.get_state().temp_c,
                }))
            context.output_cap = final_output_cap
        except Exception as e:
            tracer.logger.warning(json.dumps({
                "trace_id": trace_id,
                "stage": "thermal_check_failed",
                "error": str(e),
            }))

        # Step 7: Build final prompt and reasoning
        prompt = context.build()
        reasoning_start = time.monotonic()

        with tracer.stage("reasoning"):
            reasoning = self._get_reasoning()
            response, tokens_used = reasoning.generate(prompt, tier=tier)

        # Step 8: Reflection (skip for simple tier)
        with tracer.stage("reflection"):
            if tier != "simple":
                reflection = self._get_reflection()
                latency_cfg = get_config().section("latency")
                base_latency = latency_cfg.get(f"reasoning_{tier}", latency_cfg.get("reasoning_standard", 18000))

                reflection_result = reflection.revision_loop(
                    draft=response,
                    context=prompt,
                    plan=plan_json if plan_json else None,
                    tier=tier,
                    reasoning_model=reasoning,
                    draft_start_time=reasoning_start,
                    base_latency_ms=base_latency,
                )
                response = reflection_result.final_response
                transparency_note = reflection_result.transparency_note
                reflection_cycles = reflection_result.cycles_used
                metrics.record_reflection(reflection_result.passed, reflection_cycles)
            else:
                transparency_note = ""
                reflection_cycles = 0

        # Step 9: Update session
        with tracer.stage("session_update"):
            session.add_turn(
                summary=user_message[:100],
                tier=tier,
                tokens_used=tokens_used,
            )
            session_manager.update_session(session)

        # Step 10: Async memory write
        with tracer.stage("memory_write"):
            asyncio.create_task(self._get_writer().flush())

        total_ms = (time.monotonic() - overall_start) * 1000
        metrics.record_latency(tier, total_ms)
        metrics.record_token_utilization(tier, tokens_used, final_output_cap)

        return PipelineResult(
            response=response,
            session_id=session_id,
            tier=tier,
            latency_ms=round(total_ms, 1),
            tokens_used=tokens_used,
            memories_injected=len(memories),
            transparency_note=transparency_note,
            trace_id=trace_id,
            reflection_cycles=reflection_cycles,
            plan_steps=plan_steps_count,
            thermal_downgraded=thermal_downgraded,
        )
