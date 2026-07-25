"""Acceptance tests for real-assembly capture.

Run from repo root: .venv/bin/python -m pytest training/harvest/tests -q
"""

from __future__ import annotations

import json
from dataclasses import replace

from harness.agent.schema import EXECUTION_CONTRACT
from harness.config import ContextSettings
from harness.context.assemble import ContextItem
from harness.memory.extraction import (
    EXTRACTION_GUIDANCE,
    EXTRACTION_PROMPT,
    build_extraction_messages,
)
from harness.memory.retrieval import RELEVANCE_PROMPT
from harness.store.tasks import PlanStep, Task, canonical_json
from harness.temporal import grounding_block
from training.harvest.capture import (
    capture_control,
    capture_extraction,
    capture_plan,
    capture_relevance,
)


def _candidate(memory_id, subject_key, value):
    return {
        "memory_id": memory_id,
        "subject_key": subject_key,
        "value": value,
        "trust_tier": "user",
        "provenance": "user_stated",
    }


def test_capture_uses_authentic_harness_assembly():
    # The system prompt must be byte-identical to what the harness sends — the
    # capture module must never re-hardcode the format.
    result = capture_extraction("I moved to Brooklyn last month.")
    assert result.kept
    assert result.messages is not None
    assert result.messages[0]["content"] == f"{EXTRACTION_PROMPT}\n\n{EXTRACTION_GUIDANCE}"
    # And the user message matches the real builder shape for the abstracted text.
    expected = build_extraction_messages(
        result.messages[1]["content"].split("]\n", 1)[1].rsplit("\n[END", 1)[0],
        source_kind="session",
    )
    assert result.messages[1]["content"] == expected[1]["content"]


def test_capture_abstracts_before_assembly():
    result = capture_extraction("I moved to Brooklyn last month.")
    assert result.kept
    joined = result.messages[1]["content"]
    assert "Brooklyn" not in joined  # redacted before it reached the assembly
    assert "<PLACE>" in joined
    assert result.abstractions >= 1


def test_capture_drops_sensitive():
    result = capture_extraction("I'm allergic to penicillin.")
    assert not result.kept
    assert result.reason == "sensitive:health"
    assert result.messages is None


def test_capture_drops_secret():
    result = capture_extraction("My deploy key is AKIA1234567890ABCDEF for the push.")
    assert not result.kept
    assert result.reason.startswith("secret:")


def test_capture_skips_smalltalk():
    # Mirrors the real extractor: smalltalk turns never reach the model, so
    # there is no inference example to match.
    result = capture_extraction("thanks!")
    assert not result.kept
    assert result.reason == "smalltalk"


# --- relevance capture ---
def test_capture_relevance_authentic_and_redacted():
    result = capture_relevance(
        ["Where do I work?"],
        [_candidate("m1", "profile.employer", "Northwind Labs")],
    )
    assert result.kept
    assert result.call_site == "relevance"
    # System prompt byte-identical to the harness builder.
    assert result.messages[0]["content"] == RELEVANCE_PROMPT
    payload = json.loads(result.messages[1]["content"])
    # Ids/labels preserved; the user-derived value is abstracted.
    assert payload["candidates"][0]["memory_id"] == "m1"
    assert "Northwind" not in result.messages[1]["content"]
    assert "<NAME>" in payload["candidates"][0]["value"]
    assert result.abstractions >= 1


def test_capture_relevance_drops_sensitive_candidate():
    result = capture_relevance(
        ["What should I do this week?"],
        [_candidate("m1", "health.note", "I see a therapist on Tuesdays")],
    )
    assert not result.kept
    assert result.reason.startswith("sensitive")
    assert result.messages is None


def test_capture_relevance_drops_sensitive_query():
    result = capture_relevance(
        ["What did my doctor say?"],
        [_candidate("m1", "profile.city", "Reno")],
    )
    assert not result.kept
    assert result.reason.startswith("sensitive")


def _task(goal: str) -> Task:
    return Task(
        task_id="task_1",
        goal=goal,
        status="running",
        session_id="sess_1",
        plan_id="plan_1",
        pending_action_id=None,
        checkpoint_id=None,
        budgets={"max_steps": 5, "max_tool_calls": 5, "max_plan_revisions": 2},
        spent={"steps": 0, "tool_calls": 0, "revisions": 0},
        result=None,
        deadline_at="2026-07-24T00:00:00Z",
        created_at="2026-07-23T00:00:00Z",
        updated_at="2026-07-23T00:00:00Z",
        version=1,
        origin="api",
    )


def _step(description: str, criterion: str) -> PlanStep:
    return PlanStep(
        step_id="step_1",
        plan_id="plan_1",
        seq=1,
        description=description,
        tools=["files.read"],
        status="pending",
        completion_criteria=[
            {
                "text": criterion,
                "verification": "observational",
                "evidence": "latest.output.content",
            }
        ],
    )


def test_control_capture_uses_real_assembly_and_regenerated_grounding():
    settings = ContextSettings()
    tools = [{"type": "function", "function": {"name": "files.read"}}]
    result = capture_control(
        settings=settings,
        current_request="What does Maria Gomez prefer?",
        tool_schemas=tools,
        retrieved_memories=[
            ContextItem("retrieved_memory", "mem_opaque", "Maria Gomez likes tea.")
        ],
    )
    assert result.kept
    assert result.messages is not None
    system = result.messages[0]["content"]
    assert grounding_block().splitlines()[0] in system
    assert json.dumps(tools, separators=(",", ":"), sort_keys=True) in system
    rendered = "\n".join(message["content"] for message in result.messages)
    assert "Maria Gomez" not in rendered
    assert "source_id=mem_opaque" in rendered


def test_control_capture_drops_whole_example_for_recent_sensitive_turn_or_observation_secret():
    sensitive = capture_control(
        settings=ContextSettings(),
        current_request="Help me plan my day.",
        recent_turns=[{"role": "user", "content": "My insulin dose changed."}],
    )
    assert not sensitive.kept
    assert sensitive.reason.startswith("sensitive:")
    secret = capture_control(
        settings=ContextSettings(),
        current_request="Summarize the tool result.",
        tool_observations=[
            ContextItem(
                "tool_observation",
                "evt_opaque",
                "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456",
            )
        ],
    )
    assert not secret.kept
    assert secret.reason.startswith("secret:")


def test_control_capture_minimal_optionals():
    result = capture_control(settings=ContextSettings(), current_request="What is 2 + 2?")
    assert result.kept
    assert result.messages is not None
    assert [message["role"] for message in result.messages] == ["system", "user"]


def test_plan_capture_redacts_derived_text_and_preserves_contract_and_evidence():
    instruction = "Produce a bounded, verifiable plan for the task."
    result = capture_plan(
        settings=ContextSettings(),
        task=_task("Prepare a note for Maria Gomez."),
        steps=[_step("Read Maria Gomez's draft.", "The Maria Gomez draft is available.")],
        tool_schemas=[],
        capability_catalog=[],
        core_memory=None,
        retrieved_memories=None,
        observations=[],
        instruction=instruction,
    )
    assert result.kept
    assert result.messages is not None
    rendered = "\n".join(message["content"] for message in result.messages)
    assert EXECUTION_CONTRACT in result.messages[0]["content"]
    assert "Maria Gomez" not in rendered
    assert "latest.output.content" in rendered
    assert result.messages[-1]["content"] == instruction


def test_plan_rejection_detail_is_redacted_without_changing_template():
    detail = {"reason": "Maria Gomez was not included"}
    instruction = (
        "Produce a bounded plan.\nThe previous plan was rejected: "
        f"{canonical_json(detail)}. Return a corrected plan."
    )
    result = capture_plan(
        settings=ContextSettings(),
        task=_task("Draft a short note."),
        steps=[],
        tool_schemas=[],
        capability_catalog=[],
        core_memory=None,
        retrieved_memories=None,
        observations=[],
        instruction=instruction,
        rejection_detail=detail,
    )
    assert result.kept
    assert "Maria Gomez" not in result.messages[-1]["content"]
    assert result.messages[-1]["content"].startswith("Produce a bounded plan.")


def test_agent_capture_drops_user_derived_field_whole():
    result = capture_plan(
        settings=ContextSettings(),
        task=replace(_task("Draft a note."), goal="Summarize my therapy plan."),
        steps=[],
        tool_schemas=[],
        capability_catalog=[],
        core_memory=None,
        retrieved_memories=None,
        observations=[],
        instruction="Produce a plan.",
    )
    assert not result.kept
    assert result.reason.startswith("sensitive:")
