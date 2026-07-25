"""Consent-scoped reconstruction of every harvestable model call site."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.agent.loop import build_decision_instruction
from harness.agent.plan import _plan_schema, allowed_tool_ids, build_plan_instruction
from harness.agent.schema import (
    DECISION_SCHEMA,
    DECISION_SCHEMA_NAME,
    PLAN_SCHEMA_NAME,
)
from harness.api.app import CONTROL_SCHEMA, CONTROL_SCHEMA_NAME
from harness.config import ContextSettings
from harness.llm.client import Message
from harness.memory.extraction import EXTRACTION_SCHEMA, EXTRACTION_SCHEMA_NAME
from harness.memory.retrieval import (
    _relevance_schema,
    provenance_label,
    trust_tier,
)
from harness.store import events, memories, tasks
from harness.store.db import Database
from harness.tools.registry import ToolRegistry
from training.harvest.capture import (
    CaptureResult,
    Processor,
    capture_control,
    capture_decision,
    capture_extraction,
    capture_plan,
    capture_relevance,
)
from training.harvest.consent import ConsentSet
from training.harvest.reader import HarvestedTurn, read_opt_in_sessions

HARVEST_FORMAT_VERSION = 1
_GROUNDING_SNAPSHOT = re.compile(
    r"(?<=\[CURRENT TIME trust=runtime_clock authoritative=true\]\n)\{[^\n]+\}"
)


@dataclass(frozen=True, slots=True)
class SourcedInput:
    example_id: str
    call_site: str
    messages: list[Message]
    schema_name: str
    schema: dict[str, Any]
    source_ids: dict[str, object]
    suggested_tier: str

    @property
    def input_sha256(self) -> str:
        messages = [
            {
                **message,
                "content": _GROUNDING_SNAPSHOT.sub(
                    "<RUNTIME_CLOCK_REGENERATED>",
                    message["content"],
                ),
            }
            for message in self.messages
        ]
        encoded = json.dumps(
            {
                "messages": messages,
                "schema_name": self.schema_name,
                "schema": self.schema,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(encoded.encode()).hexdigest()

    def queue_record(self) -> dict[str, object]:
        return {
            "id": self.example_id,
            "call_site": self.call_site,
            "messages": self.messages,
            "schema_name": self.schema_name,
            "schema": self.schema,
            "source_ids": self.source_ids,
            "suggested_tier": self.suggested_tier,
            "harvest_format_version": HARVEST_FORMAT_VERSION,
            "input_sha256": self.input_sha256,
        }


@dataclass(frozen=True, slots=True)
class SourceReport:
    inputs: tuple[SourcedInput, ...]
    dropped: dict[str, int]


def _kept(
    output: list[SourcedInput],
    dropped: dict[str, int],
    *,
    capture: CaptureResult,
    example_id: str,
    schema_name: str,
    schema: dict[str, Any],
    source_ids: dict[str, object],
    suggested_tier: str,
) -> None:
    if not capture.kept or capture.messages is None:
        reason = capture.reason or "capture"
        dropped[reason] = dropped.get(reason, 0) + 1
        return
    output.append(
        SourcedInput(
            example_id,
            capture.call_site,
            capture.messages,
            schema_name,
            schema,
            source_ids,
            suggested_tier,
        )
    )


def _event_indexes(
    database: Database,
) -> tuple[dict[str, events.Event], dict[str, list[events.Event]]]:
    by_id: dict[str, events.Event] = {}
    by_task: dict[str, list[events.Event]] = {}
    for event in events.list_events(database):
        by_id[event.event_id] = event
        if event.task_id is not None:
            by_task.setdefault(event.task_id, []).append(event)
    return by_id, by_task


def _turn_event_ids(database: Database) -> dict[str, str]:
    result: dict[str, str] = {}
    for event in events.list_events(database):
        if event.type != "turn_committed":
            continue
        turn_id = event.payload.get("user_turn_id")
        if isinstance(turn_id, str):
            result[turn_id] = event.event_id
    return result


def _opted_memories(
    database: Database,
    *,
    session_ids: set[str],
    events_by_id: dict[str, events.Event],
) -> list[memories.Memory]:
    selected: list[memories.Memory] = []
    for memory in memories.list_current(database):
        if memory.source_event_id is None:
            continue
        event = events_by_id.get(memory.source_event_id)
        if event is not None and getattr(event, "session_id", None) in session_ids:
            selected.append(memory)
    return selected


def _memory_lineage_by_event(
    database: Database,
    *,
    session_ids: set[str],
    events_by_id: dict[str, events.Event],
) -> dict[str, list[str]]:
    """Include tombstones so deletion exclusions still reach derived examples."""
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT memory_id, source_event_id FROM memories WHERE source_event_id IS NOT NULL"
        ).fetchall()
    result: dict[str, list[str]] = {}
    for row in rows:
        event = events_by_id.get(row["source_event_id"])
        if event is not None and event.session_id in session_ids:
            result.setdefault(row["source_event_id"], []).append(row["memory_id"])
    return result


def source_opt_in_inputs(
    database: Database,
    session_ids: list[str],
    *,
    consents: ConsentSet,
    settings: ContextSettings,
    registry: ToolRegistry,
    processor: Processor,
) -> SourceReport:
    """Reconstruct current, authentic-shape inputs from explicitly named sessions."""
    opted = set(session_ids)
    turns = read_opt_in_sessions(database, session_ids, consents=consents)
    by_session: dict[str, list[HarvestedTurn]] = {}
    for turn in turns:
        by_session.setdefault(turn.session_id, []).append(turn)

    events_by_id, events_by_task = _event_indexes(database)
    turn_events = _turn_event_ids(database)
    opted_memories = _opted_memories(
        database,
        session_ids=opted,
        events_by_id=events_by_id,
    )
    relevance_candidates = [
        {
            "memory_id": memory.memory_id,
            "subject_key": memory.subject_key,
            "value": memory.value,
            "trust_tier": trust_tier(memory),
            "provenance": provenance_label(database, memory),
        }
        for memory in opted_memories
    ]
    memory_ids = [memory.memory_id for memory in opted_memories]
    memory_ids_by_event = _memory_lineage_by_event(
        database,
        session_ids=opted,
        events_by_id=events_by_id,
    )

    output: list[SourcedInput] = []
    dropped: dict[str, int] = {}
    for session_id, session_turns in by_session.items():
        history: list[Message] = []
        for turn in session_turns:
            if turn.role != "user":
                history.append({"role": turn.role, "content": turn.content})
                continue
            event_id = turn_events.get(getattr(turn, "turn_id", ""))
            source_ids: dict[str, object] = {"session_id": session_id}
            if event_id is not None:
                source_ids["event_id"] = event_id
                derived_memory_ids = memory_ids_by_event.get(event_id)
                if derived_memory_ids:
                    source_ids["memory_ids"] = derived_memory_ids
            suffix = f"{session_id}:{turn.seq}"
            _kept(
                output,
                dropped,
                capture=capture_extraction(turn.content, processor=processor),
                example_id=f"{suffix}:extraction",
                schema_name=EXTRACTION_SCHEMA_NAME,
                schema=EXTRACTION_SCHEMA,
                source_ids=source_ids,
                suggested_tier="deterministic",
            )
            _kept(
                output,
                dropped,
                capture=capture_control(
                    settings=settings,
                    current_request=turn.content,
                    recent_turns=history,
                    processor=processor,
                ),
                example_id=f"{suffix}:control",
                schema_name=CONTROL_SCHEMA_NAME,
                schema=CONTROL_SCHEMA,
                source_ids=source_ids,
                suggested_tier="hand_gold",
            )
            if relevance_candidates:
                relevance = capture_relevance(
                    [turn.content],
                    relevance_candidates,
                    processor=processor,
                )
                _kept(
                    output,
                    dropped,
                    capture=relevance,
                    example_id=f"{suffix}:relevance",
                    schema_name="memory_relevance",
                    schema=_relevance_schema(memory_ids),
                    source_ids={**source_ids, "memory_ids": memory_ids},
                    suggested_tier="hand_gold",
                )
            history.append({"role": "user", "content": turn.content})

    for task in tasks.list_all(database):
        if task.session_id not in opted:
            continue
        steps = tasks.get_steps(database, task.plan_id)
        allowed = allowed_tool_ids(registry, task.goal)
        prior = tasks.prior_session_context(database, task.task_id)
        observations = tasks.recent_observations(database, task.task_id)
        task_source_ids: dict[str, object] = {
            "session_id": task.session_id,
            "task_id": task.task_id,
            "event_ids": [event.event_id for event in events_by_task.get(task.task_id, [])],
        }
        task_memory_ids = sorted(
            {
                memory_id
                for event in events_by_task.get(task.task_id, [])
                for memory_id in memory_ids_by_event.get(event.event_id, [])
            }
        )
        if task_memory_ids:
            task_source_ids["memory_ids"] = task_memory_ids
        plan_capture = capture_plan(
            settings=settings,
            task=task,
            steps=steps,
            tool_schemas=registry.schemas(allowed),
            capability_catalog=registry.capability_catalog(allowed_tools=set(allowed)),
            core_memory=None,
            retrieved_memories=None,
            prior_tasks=prior,
            observations=observations,
            instruction=build_plan_instruction(allowed),
            processor=processor,
        )
        _kept(
            output,
            dropped,
            capture=plan_capture,
            example_id=f"{task.task_id}:plan",
            schema_name=PLAN_SCHEMA_NAME,
            schema=_plan_schema(allowed),
            source_ids=task_source_ids,
            suggested_tier="hand_gold",
        )
        rejected = next(
            (
                event
                for event in reversed(events_by_task.get(task.task_id, []))
                if event.type == "plan_rejected"
            ),
            None,
        )
        if rejected is not None:
            rule = str(rejected.payload.get("rule_id") or "P0_STRUCTURED_OUTPUT")
            detail = {key: value for key, value in rejected.payload.items() if key != "rule_id"}
            rejected_capture = capture_plan(
                settings=settings,
                task=task,
                steps=steps,
                tool_schemas=registry.schemas(allowed),
                capability_catalog=registry.capability_catalog(allowed_tools=set(allowed)),
                core_memory=None,
                retrieved_memories=None,
                prior_tasks=prior,
                observations=observations,
                instruction=build_plan_instruction(
                    allowed,
                    revision=bool(task.spent.get("revisions", 0)),
                    rejection_rule=rule,
                    rejection_detail=detail,
                ),
                rejection_detail=detail,
                processor=processor,
            )
            _kept(
                output,
                dropped,
                capture=rejected_capture,
                example_id=f"{task.task_id}:plan_rejection",
                schema_name=PLAN_SCHEMA_NAME,
                schema=_plan_schema(allowed),
                source_ids={
                    **task_source_ids,
                    "event_id": rejected.event_id,
                },
                suggested_tier="hand_gold",
            )

        active = next((step for step in steps if step.status == "active"), None)
        all_complete = bool(steps) and all(
            step.status in {"completed", "skipped"} for step in steps
        )
        decision_capture = capture_decision(
            settings=settings,
            task=task,
            steps=steps,
            tool_schemas=registry.schemas(active.tools if active else []),
            capability_catalog=registry.capability_catalog(allowed_tools=set(allowed)),
            core_memory=None,
            retrieved_memories=None,
            prior_tasks=prior,
            observations=observations,
            instruction=build_decision_instruction(
                all_steps_complete=all_complete,
                active_step_ready=False,
            ),
            processor=processor,
        )
        _kept(
            output,
            dropped,
            capture=decision_capture,
            example_id=f"{task.task_id}:decision",
            schema_name=DECISION_SCHEMA_NAME,
            schema=DECISION_SCHEMA,
            source_ids=task_source_ids,
            suggested_tier="hand_gold",
        )
    return SourceReport(tuple(output), dropped)


def write_label_queue(path: str | Path, report: SourceReport) -> None:
    """Write only abstracted inputs plus opaque provenance for operator labeling."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(
        json.dumps(item.queue_record(), ensure_ascii=False, separators=(",", ":")) + "\n"
        for item in report.inputs
    )
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_text(body, encoding="utf-8")
    temporary.replace(target)
