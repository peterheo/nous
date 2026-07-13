"""Structured plan production, deterministic validation, and commit."""

from __future__ import annotations

from typing import Any

from harness.agent import validators
from harness.agent.context import assemble_agent_context
from harness.agent.schema import (
    PLAN_SCHEMA,
    PLAN_SCHEMA_NAME,
    SchemaValueError,
    validate_plan_document,
)
from harness.config import ContextSettings, estimate_tokens
from harness.llm.client import LLMProvider, StructuredOutputError
from harness.store import core, tasks
from harness.store.db import Database
from harness.tools.registry import ToolRegistry


class PlanRejected(ValueError):  # noqa: N818 - domain term from the build spec
    def __init__(self, rule_id: str, detail: dict[str, Any] | None = None) -> None:
        self.rule_id = rule_id
        self.detail = detail or {}
        super().__init__(rule_id)


def validate_plan(steps: list[dict[str, Any]], *, task: tasks.Task, registry: ToolRegistry) -> None:
    if not steps or len(steps) > int(task.budgets["max_steps"]):
        raise PlanRejected("P4_STEP_BUDGET")
    for step in steps:
        criteria = step["completion_criteria"]
        if not criteria:
            raise PlanRejected("P1_CRITERIA_REQUIRED")
        unknown_tools = [tool_id for tool_id in step["tools"] if registry.get(tool_id) is None]
        if unknown_tools:
            raise PlanRejected("P1_TOOL_REGISTERED", {"unknown_tools": sorted(set(unknown_tools))})
        for criterion in criteria:
            verification = criterion.get("verification")
            if verification not in {"deterministic", "observational", "asserted"}:
                raise PlanRejected("P1_VERIFICATION_CLASS")
            if verification == "deterministic" and (
                not isinstance(criterion.get("validator"), str)
                or not validators.is_registered(criterion["validator"])
            ):
                raise PlanRejected("P2_VALIDATOR_REGISTERED")
            if verification == "observational" and not isinstance(criterion.get("evidence"), str):
                raise PlanRejected("P2_EVIDENCE_REQUIRED")

    side_effect_indexes = [
        index
        for index, step in enumerate(steps)
        if any(
            registry.get(tool_id) is not None and registry.get(tool_id).side_effect_level != "none"  # type: ignore[union-attr]
            for tool_id in step["tools"]
        )
    ]
    if side_effect_indexes:
        last = max(side_effect_indexes)
        for step in steps[: last + 1]:
            if not any(
                criterion["verification"] in {"deterministic", "observational"}
                for criterion in step["completion_criteria"]
            ):
                raise PlanRejected("P3_SIDE_EFFECT_VERIFIABILITY")

    if estimate_tokens(tasks.canonical_json(steps)) > int(task.budgets["max_output_tokens_plan"]):
        raise PlanRejected("P4_TOKEN_BUDGET")


async def produce(
    database: Database,
    llm: LLMProvider,
    registry: ToolRegistry,
    *,
    task_id: str,
    context_settings: ContextSettings,
    trace_id: str,
    revision: bool = False,
) -> tasks.Plan:
    """Produce and commit a plan, repairing/replanning once on any rejection."""
    last_rule = "P0_STRUCTURED_OUTPUT"
    last_detail: dict[str, Any] = {}
    allowed_tools = registry.tool_ids()
    for attempt in range(2):
        task = tasks.get(database, task_id)
        core_value = core.served(database)
        messages = assemble_agent_context(
            settings=context_settings,
            task=task,
            steps=tasks.get_steps(database, task.plan_id),
            tool_schemas=registry.schemas(allowed_tools),
            core_memory=core_value.content if core_value else None,
            observations=tasks.recent_observations(database, task_id),
            instruction=(
                (
                    "Produce a revised plan for the task. Preserve verified progress."
                    if revision
                    else "Produce a bounded, verifiable plan for the task."
                )
                + f"\nRegistered tool IDs are exactly: {tasks.canonical_json(allowed_tools)}."
                + " Use an empty tools array for steps that need no tool. Never invent a tool ID."
                + (
                    f"\nThe previous plan was rejected by {last_rule}: "
                    f"{tasks.canonical_json(last_detail)}. Return a corrected plan."
                    if attempt
                    else ""
                )
            ),
        )
        try:
            raw = await llm.chat_structured(
                messages,
                schema_name=PLAN_SCHEMA_NAME,
                schema=PLAN_SCHEMA,
                max_output_tokens=int(task.budgets["max_output_tokens_plan"]),
            )
            steps = validate_plan_document(raw)
            validate_plan(steps, task=task, registry=registry)
        except StructuredOutputError:
            last_rule = "P0_STRUCTURED_OUTPUT"
            last_detail = {"reason": "structured output did not match the schema"}
        except SchemaValueError as error:
            last_rule = f"P0_{error}"
            last_detail = {"reason": str(error)}
        except PlanRejected as error:
            last_rule = error.rule_id
            last_detail = error.detail
        else:
            return tasks.commit_plan(database, task_id, steps, trace_id=trace_id, revision=revision)
        tasks.reject_plan(
            database,
            task_id,
            trace_id=trace_id,
            rule_id=last_rule,
            detail=last_detail,
        )
        if attempt == 0:
            continue
    task = tasks.get(database, task_id)
    failure = f"plan rejected: {last_rule}"
    if last_detail.get("unknown_tools"):
        failure += f" (unknown tools: {', '.join(last_detail['unknown_tools'])})"
    tasks.transition(
        database,
        task_id,
        "failed",
        trace_id=trace_id,
        expected_version=task.version,
        result=tasks.partial_result(database, task_id, failure),
    )
    raise PlanRejected(last_rule)
