"""Read-only corpus analysis for the agent-step efficiency investigation.

The module deliberately has no database access other than the public store
readers named by the work specification. load_corpus creates a small in-memory
snapshot, after which the classifiers operate only on that snapshot.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent))

from harness.store import events as store_events
from harness.store import tasks as store_tasks
from harness.store.db import Database

Json = dict[str, Any]

GOAL_SHAPES = (
    "calendar_write",
    "schedule_read",
    "weather_lookup",
    "web_research",
    "status_check",
    "other",
)
STALL_SIGNALS = frozenset({"decision_refused", "loop_detected", "invalid_decision_output"})
EVIDENCE_FAMILIES = (
    "receipt_root",
    "http_status",
    "http_body",
    "mcp_result",
    "reconciliation",
    "other",
)
Q3_STATES = (
    "null",
    "false",
    "absent",
    "no_receipt",
    "ambiguous_criterion",
    "unexpected_passing_value",
)
OUTCOME_CLASSES = (
    "recovery",
    "productive_dispatch",
    "uncited_dispatch",
    "step_progress",
    "other",
)
REVISION_CATEGORIES = (
    "objective_criterion_removed",
    "observational_to_asserted",
    "evidence_weakened_to_latest_ok",
    "evidence_path_shortened",
    "step_removed_or_repurposed",
    "no_structural_weakening_found",
)


@dataclass(frozen=True, slots=True)
class Corpus:
    """The public-store snapshot used by the deterministic analysis."""

    tasks: list[store_tasks.Task]
    events: list[store_events.Event]
    events_by_task: dict[str, list[store_events.Event]]
    actions_by_task: dict[str, list[store_tasks.Action]]
    plans_by_task: dict[str, list[store_tasks.Plan]]
    steps_by_task: dict[str, list[store_tasks.PlanStep]]


def load_corpus(database: Database) -> Corpus:
    """Load the corpus exclusively through the work-spec public store APIs."""
    corpus_tasks = store_tasks.list_all(database)
    corpus_events = store_events.list_events(database)
    events_by_task: dict[str, list[store_events.Event]] = defaultdict(list)
    for event in corpus_events:
        if event.task_id is not None:
            events_by_task[event.task_id].append(event)

    actions_by_task: dict[str, list[store_tasks.Action]] = {}
    plans_by_task: dict[str, list[store_tasks.Plan]] = {}
    steps_by_task: dict[str, list[store_tasks.PlanStep]] = {}
    for task in corpus_tasks:
        actions_by_task[task.task_id] = store_tasks.list_actions(database, task.task_id)
        plans = store_tasks.list_plans(database, task.task_id)
        plans_by_task[task.task_id] = plans
        steps: list[store_tasks.PlanStep] = []
        for plan in plans:
            steps.extend(store_tasks.get_steps(database, plan.plan_id))
        steps_by_task[task.task_id] = steps

    return Corpus(
        tasks=corpus_tasks,
        events=corpus_events,
        events_by_task=dict(events_by_task),
        actions_by_task=actions_by_task,
        plans_by_task=plans_by_task,
        steps_by_task=steps_by_task,
    )


def _instant(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _event_time(event: store_events.Event) -> datetime:
    return _instant(event.created_at) or datetime.min.replace(tzinfo=UTC)


def _number(value: float) -> float | int:
    rounded = round(value, 3)
    return int(rounded) if rounded.is_integer() else rounded


def _median(values: list[float]) -> float | int | None:
    if not values:
        return None
    return _number(float(statistics.median(values)))


def classify_goal(task: store_tasks.Task, actions: Iterable[store_tasks.Action]) -> str:
    """Keep calendar tool evidence specific, then preserve the weather stratum."""
    tool_ids = [action.tool_id for action in actions]
    if any(
        tool in {"mcp.gcal.create_event", "mcp.gcal.update_event", "mcp.gcal.delete_event"}
        for tool in tool_ids
    ):
        return "calendar_write"
    if any(tool in {"mcp.gcal.list_events", "mcp.gcal.get_event"} for tool in tool_ids):
        return "schedule_read"
    goal = task.goal.casefold()
    if any(
        word in goal for word in ("weather", "forecast", "temperature", "rain", "snow", "storm")
    ):
        return "weather_lookup"
    if any(
        tool in {"web_search", "web_fetch"}
        or tool.startswith("mcp.exa.")
        or tool.startswith("mcp.firecrawl.")
        for tool in tool_ids
    ):
        return "web_research"
    if task.origin.startswith("schedule:") or any(
        tool.startswith("mcp.nous-status.") for tool in tool_ids
    ):
        return "status_check"
    return "other"


def _q1(corpus: Corpus, minimum_events: int, minimum_stratum_size: int) -> Json:
    task_counts = {shape: 0 for shape in GOAL_SHAPES}
    strata: dict[str, Json] = {
        shape: {"n": 0, "stalled": 0, "clean": 0, "stalled_spans": [], "clean_spans": []}
        for shape in GOAL_SHAPES
    }
    for task in corpus.tasks:
        shape = classify_goal(task, corpus.actions_by_task.get(task.task_id, []))
        task_counts[shape] += 1
        task_events = corpus.events_by_task.get(task.task_id, [])
        if len(task_events) < minimum_events or not task_events:
            continue
        first = _event_time(task_events[0])
        last = _event_time(task_events[-1])
        span = max(0.0, (last - first).total_seconds())
        stalled = any(event.type in STALL_SIGNALS for event in task_events)
        group = strata[shape]
        group["n"] += 1
        group["stalled" if stalled else "clean"] += 1
        group["stalled_spans" if stalled else "clean_spans"].append(span)

    rendered: dict[str, Json] = {}
    eligible: list[str] = []
    for shape in GOAL_SHAPES:
        group = strata[shape]
        enough = group["stalled"] >= minimum_stratum_size and group["clean"] >= minimum_stratum_size
        stalled_median = _median(group["stalled_spans"]) if enough else "insufficient_sample"
        clean_median = _median(group["clean_spans"]) if enough else "insufficient_sample"
        if enough:
            gap: float | str = _number(float(stalled_median) - float(clean_median))
            eligible.append(shape)
        else:
            gap = "insufficient_sample"
        rendered[shape] = {
            "n": group["n"],
            "stalled": group["stalled"],
            "clean": group["clean"],
            "median_stalled_seconds": stalled_median,
            "median_clean_seconds": clean_median,
            "stalled_minus_clean_seconds": gap,
        }
    return {
        "minimum_events": minimum_events,
        "minimum_stratum_size": minimum_stratum_size,
        "task_counts_by_goal_shape": task_counts,
        "eligible_strata": eligible,
        "strata": rendered,
    }


def _failure_details(event: store_events.Event) -> list[str]:
    failures = event.payload.get("failures")
    if not isinstance(failures, list):
        return []
    return [failure.get("detail") for failure in failures if isinstance(failure, dict)]


def _refusal_kind(events: list[store_events.Event]) -> str:
    details = [detail for event in events for detail in _failure_details(event)]
    bare = bool(details) and all(detail == "observational evidence" for detail in details)
    rich = bool(details) and all(detail != "observational evidence" for detail in details)
    if bare:
        return "bare"
    if rich:
        return "rich"
    return "mixed"


def _repeated_pairs(corpus: Corpus) -> tuple[Json, list[tuple[str, list[store_events.Event]]]]:
    counts = {kind: 0 for kind in ("bare", "rich", "mixed", "unpaired")}
    identical = {"true": 0, "false": 0}
    pairs: list[tuple[str, list[store_events.Event]]] = []
    total = 0
    for task in corpus.tasks:
        task_events = corpus.events_by_task.get(task.task_id, [])
        for loop in task_events:
            if (
                loop.type != "loop_detected"
                or loop.payload.get("reason") != "repeated_completion_refusal"
            ):
                continue
            total += 1
            step_id = loop.payload.get("step_id")
            previous = [
                event
                for event in task_events
                if event.event_seq < loop.event_seq
                and event.type == "decision_refused"
                and event.payload.get("reason") == "completion_criteria_failed"
                and event.payload.get("step_id") == step_id
            ][-2:]
            if len(previous) != 2:
                counts["unpaired"] += 1
                continue
            kind = _refusal_kind(previous)
            counts[kind] += 1
            identical["true" if previous[0].payload == previous[1].payload else "false"] += 1
            pairs.append((task.task_id, previous))
    return {
        "total": total,
        "paired": total - counts["unpaired"],
        "classification_counts": counts,
        "identical_payload_counts": identical,
        "decision_change_observable": False,
        "limitation": "The corpus cannot show changes to claimed criteria or other decision fields.",
    }, pairs


def _field(value: Any, path: str) -> tuple[bool, Any]:
    current = value
    normalized = path.removeprefix("$").strip(".")
    if not normalized:
        return True, current
    for part in normalized.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _evidence_family(evidence: str) -> str:
    path = evidence.split(".")[1:] if "." in evidence else []
    if not path:
        return "other"
    if path[0] == "reconciliation":
        return "reconciliation"
    if path[0] != "output":
        return "receipt_root"
    if len(path) > 1 and path[1] == "status_code":
        return "http_status"
    if len(path) > 1 and path[1] == "body":
        return "http_body"
    if len(path) > 1 and path[1] == "mcp_result":
        return "mcp_result"
    return "other"


def _step_key(step: store_tasks.PlanStep) -> tuple[str, tuple[str, ...]]:
    return step.description, tuple(sorted(set(step.tools)))


def _historical_receipts(
    corpus: Corpus,
    task_id: str,
    step_id: str,
    refusal_time: datetime,
) -> list[store_tasks.Action]:
    steps = corpus.steps_by_task.get(task_id, [])
    target = next((step for step in steps if step.step_id == step_id), None)
    if target is None:
        return []
    lineage = {step.step_id for step in steps if _step_key(step) == _step_key(target)}
    eligible = [
        action
        for action in corpus.actions_by_task.get(task_id, [])
        if action.step_id in lineage
        and action.receipt is not None
        and (_instant(action.updated_at) or datetime.max.replace(tzinfo=UTC)) <= refusal_time
    ]
    return sorted(
        eligible,
        key=lambda action: (
            _instant(action.updated_at) or datetime.min.replace(tzinfo=UTC),
            action.action_id,
        ),
        reverse=True,
    )


def _resolve_from_receipts(receipts: list[store_tasks.Action], evidence: str) -> str:
    target, separator, path = evidence.partition(".")
    if not separator:
        return "absent"
    candidates = (
        receipts
        if target == "latest"
        else [action for action in receipts if action.action_id == target]
    )
    if not candidates:
        return "no_receipt"
    for action in candidates:
        found, value = _field(action.receipt, path)
        if not found:
            continue
        if value is None:
            return "null"
        if value is False:
            return "false"
        return "unexpected_passing_value"
    return "absent"


def _q3(corpus: Corpus) -> Json:
    counts = {
        shape: {family: {state: 0 for state in Q3_STATES} for family in EVIDENCE_FAMILIES}
        for shape in GOAL_SHAPES
    }
    total = 0
    for task in corpus.tasks:
        shape = classify_goal(task, corpus.actions_by_task.get(task.task_id, []))
        step_map = {step.step_id: step for step in corpus.steps_by_task.get(task.task_id, [])}
        for event in corpus.events_by_task.get(task.task_id, []):
            if (
                event.type != "decision_refused"
                or event.payload.get("reason") != "completion_criteria_failed"
            ):
                continue
            step_id = event.payload.get("step_id")
            step = step_map.get(step_id)
            for failure in event.payload.get("failures", []):
                if (
                    not isinstance(failure, dict)
                    or failure.get("detail") != "observational evidence"
                ):
                    continue
                total += 1
                criterion_text = failure.get("criterion")
                matching = [
                    criterion
                    for criterion in (step.completion_criteria if step else [])
                    if criterion.get("verification") == "observational"
                    and criterion.get("text") == criterion_text
                ]
                if len(matching) != 1:
                    state = "ambiguous_criterion"
                    family = "other"
                else:
                    evidence = matching[0].get("evidence")
                    if not isinstance(evidence, str):
                        state = "ambiguous_criterion"
                        family = "other"
                    else:
                        family = _evidence_family(evidence)
                        refusal_time = _event_time(event)
                        receipts = (
                            _historical_receipts(corpus, task.task_id, step_id, refusal_time)
                            if isinstance(step_id, str)
                            else []
                        )
                        state = _resolve_from_receipts(receipts, evidence)
                counts[shape][family][state] += 1
    return {
        "inference": "Reconstructed from immutable plan/action history and timestamps; not a recorded value.",
        "total_bare_observational_failures": total,
        "states": counts,
    }


def _cited_action_ids(corpus: Corpus, task_id: str) -> set[str]:
    cited: set[str] = set()
    actions = corpus.actions_by_task.get(task_id, [])
    steps = corpus.steps_by_task.get(task_id, [])
    for step in steps:
        if step.status != "completed":
            continue
        lineage = {
            candidate.step_id for candidate in steps if _step_key(candidate) == _step_key(step)
        }
        receipts = sorted(
            [
                action
                for action in actions
                if action.step_id in lineage and action.receipt is not None
            ],
            key=lambda action: (
                _instant(action.updated_at) or datetime.min.replace(tzinfo=UTC),
                action.action_id,
            ),
            reverse=True,
        )
        for criterion in step.completion_criteria:
            if criterion.get("verification") != "observational" or not isinstance(
                criterion.get("evidence"), str
            ):
                continue
            target, separator, path = criterion["evidence"].partition(".")
            if not separator or target != "latest":
                continue
            for action in receipts:
                found, value = _field(action.receipt, path)
                if not found:
                    continue
                if value is not None and value is not False:
                    cited.add(action.action_id)
                break
    return cited


def _segments(task_events: list[store_events.Event]) -> list[list[store_events.Event]]:
    committed = [event for event in task_events if event.type == "plan_committed"]
    if not committed:
        return []
    committed_index = next(
        index for index, event in enumerate(task_events) if event is committed[0]
    )
    boundaries = [
        index
        for index, event in enumerate(task_events)
        if index > committed_index
        and (
            event.type == "memory_retrieval_completed"
            or (event.type == "degraded_retrieval" and event.payload.get("scope") == "agent")
        )
    ]
    starts: list[int] = []
    previous_boundary: int | None = None
    for boundary in boundaries:
        if previous_boundary is None or boundary != previous_boundary + 1:
            starts.append(boundary)
        previous_boundary = boundary
    return [
        task_events[start:end]
        for start, end in zip(starts, [*starts[1:], len(task_events)], strict=True)
    ]


def _dispatch_ids(segment: list[store_events.Event]) -> list[str]:
    action_ids: list[str] = []
    for event in segment:
        if event.type == "action_dispatched" and isinstance(event.payload.get("action_id"), str):
            action_ids.append(event.payload["action_id"])
        elif event.type == "parallel_actions_dispatched":
            action_ids.extend(
                action_id
                for action_id in event.payload.get("action_ids", [])
                if isinstance(action_id, str)
            )
    return action_ids


def _segment_class(segment: list[store_events.Event], cited: set[str]) -> str:
    types = {event.type for event in segment}
    if types & {
        "decision_refused",
        "invalid_decision_output",
        "action_denied",
        "loop_detected",
        "completion_without_tool_call",
        "plan_revised",
    }:
        return "recovery"
    dispatched = _dispatch_ids(segment)
    if dispatched and any(action_id in cited for action_id in dispatched):
        return "productive_dispatch"
    if dispatched:
        return "uncited_dispatch"
    if "task_transition" in types and any(
        event.payload.get("to") == "completed"
        for event in segment
        if event.type == "task_transition"
    ):
        return "step_progress"
    if any(
        event.type == "checkpoint_written" and event.payload.get("reason") == "step_completed"
        for event in segment
    ):
        return "step_progress"
    return "other"


def _q4(corpus: Corpus) -> Json:
    class_counts = {name: 0 for name in OUTCOME_CLASSES}
    reconciliation: list[Json] = []
    persisted_steps = 0
    observed_segments = 0
    for task in corpus.tasks:
        task_events = corpus.events_by_task.get(task.task_id, [])
        segments = _segments(task_events)
        if not segments and not any(event.type == "plan_committed" for event in task_events):
            continue
        cited = _cited_action_ids(corpus, task.task_id)
        for segment in segments:
            class_name = _segment_class(segment, cited)
            class_counts[class_name] += 1
        spent_steps = int(task.spent.get("steps", 0))
        observed = len(segments)
        persisted_steps += spent_steps
        observed_segments += observed
        reconciliation.append(
            {
                "task_id": task.task_id,
                "persisted_steps": spent_steps,
                "observed_segments": observed,
                "difference": observed - spent_steps,
            }
        )
    denominator = sum(class_counts.values())
    outcomes = {
        name: {
            "n": class_counts[name],
            "percentage": _number(100 * class_counts[name] / denominator) if denominator else 0,
        }
        for name in OUTCOME_CLASSES
    }
    return {
        "outcomes": outcomes,
        "persisted_steps": persisted_steps,
        "observed_segments": observed_segments,
        "unsegmented_persisted_steps": sum(
            max(0, item["persisted_steps"] - item["observed_segments"]) for item in reconciliation
        ),
        "unmatched_observed_segments": sum(
            max(0, item["observed_segments"] - item["persisted_steps"]) for item in reconciliation
        ),
        "reconciliation": reconciliation,
    }


def _criterion_map(step: store_tasks.PlanStep) -> dict[str, list[Json]]:
    result: dict[str, list[Json]] = defaultdict(list)
    for criterion in step.completion_criteria:
        text = criterion.get("text")
        if isinstance(text, str):
            result[text].append(criterion)
    return result


def _path_shortened(old: str, new: str) -> bool:
    old_parts = old.split(".")
    new_parts = new.split(".")
    return len(new_parts) < len(old_parts) and old != new


def _revision_pair_categories(old: store_tasks.PlanStep, new: store_tasks.PlanStep) -> list[str]:
    categories: set[str] = set()
    old_by_text = _criterion_map(old)
    new_by_text = _criterion_map(new)
    if any(text not in new_by_text for text in old_by_text):
        categories.add("objective_criterion_removed")
    for text, old_criteria in old_by_text.items():
        if text not in new_by_text:
            continue
        for prior in old_criteria:
            for current in new_by_text[text]:
                if (
                    prior.get("verification") == "observational"
                    and current.get("verification") == "asserted"
                ):
                    categories.add("observational_to_asserted")
                if (
                    prior.get("verification") == "observational"
                    and current.get("verification") == "observational"
                ):
                    prior_evidence = prior.get("evidence")
                    current_evidence = current.get("evidence")
                    if (
                        isinstance(prior_evidence, str)
                        and current_evidence == "latest.ok"
                        and prior_evidence != current_evidence
                    ):
                        categories.add("evidence_weakened_to_latest_ok")
                    if (
                        isinstance(prior_evidence, str)
                        and isinstance(current_evidence, str)
                        and _path_shortened(prior_evidence, current_evidence)
                    ):
                        categories.add("evidence_path_shortened")
    return sorted(categories, key=REVISION_CATEGORIES.index)


def _q5(corpus: Corpus) -> Json:
    counts = {category: 0 for category in REVISION_CATEGORIES}
    candidates: list[Json] = []
    revision_pairs = 0
    for task in corpus.tasks:
        plans = corpus.plans_by_task.get(task.task_id, [])
        steps = corpus.steps_by_task.get(task.task_id, [])
        by_plan = {
            plan.plan_id: [step for step in steps if step.plan_id == plan.plan_id] for plan in plans
        }
        for old_plan, new_plan in zip(plans, plans[1:]):
            revision_pairs += 1
            old_steps = by_plan.get(old_plan.plan_id, [])
            new_steps = by_plan.get(new_plan.plan_id, [])
            old_by_key: dict[tuple[str, tuple[str, ...]], list[store_tasks.PlanStep]] = defaultdict(
                list
            )
            new_by_key: dict[tuple[str, tuple[str, ...]], list[store_tasks.PlanStep]] = defaultdict(
                list
            )
            for step in old_steps:
                old_by_key[_step_key(step)].append(step)
            for step in new_steps:
                new_by_key[_step_key(step)].append(step)
            categories: set[str] = set()
            for key in set(old_by_key) | set(new_by_key):
                prior = old_by_key.get(key, [])
                current = new_by_key.get(key, [])
                if len(prior) != 1 or len(current) != 1:
                    categories.add("step_removed_or_repurposed")
                else:
                    categories.update(_revision_pair_categories(prior[0], current[0]))
            if not categories:
                categories.add("no_structural_weakening_found")
            for category in sorted(categories, key=REVISION_CATEGORIES.index):
                counts[category] += 1
            review_categories = [
                category for category in categories if category != "no_structural_weakening_found"
            ]
            if review_categories:
                candidates.append(
                    {
                        "task_id": task.task_id,
                        "from_version": old_plan.version,
                        "to_version": new_plan.version,
                        "categories": sorted(review_categories, key=REVISION_CATEGORIES.index),
                    }
                )
    return {
        "revision_pairs": revision_pairs,
        "category_counts": counts,
        "manual_review_candidates": candidates,
    }


def _failure_marker(event: store_events.Event) -> str | None:
    if event.type == "budget_exhausted":
        return "budget_exhausted"
    if event.type == "action_denied":
        return "action_denied"
    if event.type == "plan_rejected":
        return "plan_rejected"
    if event.type == "completion_without_tool_call":
        return "completion_without_tool_call"
    if event.type == "action_completed" and event.payload.get("status") == "failed":
        return "tool_or_ingest_failure"
    if event.type == "ingest_failed":
        return "tool_or_ingest_failure"
    if event.type in {
        "reconciliation_started",
        "external_ambiguity_routed",
        "task_reconciled",
    }:
        return "reconciliation_or_recovery"
    return None


def _q6(corpus: Corpus) -> Json:
    signatures = {
        name: {"n": 0, "result_present": {"true": 0, "false": 0}}
        for name in (
            "budget_exhausted",
            "action_denied",
            "plan_rejected",
            "completion_without_tool_call",
            "tool_or_ingest_failure",
            "reconciliation_or_recovery",
            "no_recorded_cause",
        )
    }
    for task in corpus.tasks:
        if task.status != "failed":
            continue
        task_events = corpus.events_by_task.get(task.task_id, [])
        if any(event.type in STALL_SIGNALS for event in task_events):
            continue
        terminal = [
            event
            for event in task_events
            if event.type == "task_transition" and event.payload.get("to") == "failed"
        ]
        cutoff = terminal[-1].event_seq if terminal else float("inf")
        markers = [
            (event.event_seq, marker)
            for event in task_events
            if event.event_seq < cutoff and (marker := _failure_marker(event)) is not None
        ]
        signature = max(markers, default=(0, "no_recorded_cause"))[1]
        result_key = "true" if task.result is not None else "false"
        signatures[signature]["n"] += 1
        signatures[signature]["result_present"][result_key] += 1
    return {"failure_signatures": signatures}


def _recommendation(q1: Json, q2: Json, q3: Json) -> str:
    eligible = [
        value["stalled_minus_clean_seconds"]
        for value in q1["strata"].values()
        if isinstance(value["stalled_minus_clean_seconds"], (int, float))
    ]
    if not eligible:
        return "evaluate"
    if not any(value > 0 for value in eligible):
        return "stop"
    pair_counts = q2["classification_counts"]
    bare_pairs = pair_counts["bare"]
    repeated_pairs = q2["paired"]
    resolved_falsy = sum(
        values["null"] + values["false"]
        for families in q3["states"].values()
        for values in families.values()
    )
    if (
        resolved_falsy > repeated_pairs
        and resolved_falsy >= 2
        and bare_pairs >= pair_counts["rich"]
    ):
        return "specify_falsy_detail"
    return "evaluate"


def analyze_corpus(
    corpus: Corpus,
    *,
    minimum_events: int = 5,
    minimum_stratum_size: int = 5,
) -> Json:
    """Build the stable report from an already-loaded corpus snapshot."""
    q1 = _q1(corpus, minimum_events, minimum_stratum_size)
    q2, _pairs = _repeated_pairs(corpus)
    q3 = _q3(corpus)
    q4 = _q4(corpus)
    q5 = _q5(corpus)
    q6 = _q6(corpus)
    watermark_event = max(
        corpus.events,
        key=lambda event: (_event_time(event), event.created_at),
        default=None,
    )
    report = {
        "format_version": 1,
        "corpus_watermark": watermark_event.created_at if watermark_event else None,
        "options": {
            "minimum_events": minimum_events,
            "minimum_stratum_size": minimum_stratum_size,
        },
        "q1_latency": q1,
        "q2_repeated_refusals": q2,
        "q3_resolved_falsy": q3,
        "q4_outcomes": q4,
        "q5_revision_integrity": q5,
        "q6_failure_signatures": q6,
    }
    report["recommendation"] = _recommendation(q1, q2, q3)
    return report


def analyze(
    database: Database,
    *,
    minimum_events: int = 5,
    minimum_stratum_size: int = 5,
) -> Json:
    return analyze_corpus(
        load_corpus(database),
        minimum_events=minimum_events,
        minimum_stratum_size=minimum_stratum_size,
    )


def render_json(report: Json) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + chr(10)


def _markdown_table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(str(value) for value in row) + " |" for row in rows)
    return lines


def render_markdown(report: Json) -> str:
    q1 = report["q1_latency"]
    lines = [
        "# Agent-step efficiency corpus report",
        "",
        f"Corpus watermark: {report['corpus_watermark']}",
        f"Minimum task events: {q1['minimum_events']}; minimum stalled/clean stratum size: "
        f"{q1['minimum_stratum_size']}.",
        "",
        "## Q1 — recoverable latency",
        "",
    ]
    lines.extend(
        _markdown_table(
            [
                "goal shape",
                "n",
                "stalled",
                "clean",
                "stalled median (s)",
                "clean median (s)",
                "gap (s)",
            ],
            [
                [
                    shape,
                    values["n"],
                    values["stalled"],
                    values["clean"],
                    values["median_stalled_seconds"],
                    values["median_clean_seconds"],
                    values["stalled_minus_clean_seconds"],
                ]
                for shape, values in q1["strata"].items()
            ],
        )
    )
    task_counts = q1["task_counts_by_goal_shape"]
    lines.extend(
        [
            "",
            "All corpus tasks by classifier: "
            + ", ".join(f"{shape}={task_counts[shape]}" for shape in GOAL_SHAPES)
            + ".",
            "Eligible strata: "
            + (", ".join(q1["eligible_strata"]) if q1["eligible_strata"] else "none")
            + ".",
        ]
    )
    lines.extend(["", "## Q2 — repeated refusal pairs", ""])
    q2 = report["q2_repeated_refusals"]
    lines.extend(
        _markdown_table(
            ["classification", "n"],
            [[key, value] for key, value in q2["classification_counts"].items()],
        )
    )
    identical = q2["identical_payload_counts"]
    lines.extend(
        [
            "",
            f"Repeated-completion loops: {q2['total']}; paired: {q2['paired']}.",
            f"Paired refusal payloads identical: {identical['true']}; different: "
            f"{identical['false']}.",
            "Decision change observable: false.",
            q2["limitation"],
            "",
        ]
    )
    lines.extend(
        [
            "## Q3 — resolved null versus false",
            "",
            report["q3_resolved_falsy"]["inference"],
            f"Bare observational failures reconstructed: "
            f"{report['q3_resolved_falsy']['total_bare_observational_failures']}.",
            "",
        ]
    )
    q3_rows: list[list[Any]] = []
    for shape in GOAL_SHAPES:
        for family in EVIDENCE_FAMILIES:
            values = report["q3_resolved_falsy"]["states"][shape][family]
            if sum(values.values()):
                q3_rows.append([shape, family, *[values[state] for state in Q3_STATES]])
    lines.extend(
        _markdown_table(
            ["goal shape", "evidence family", *Q3_STATES],
            q3_rows or [["-", "-", *([0] * len(Q3_STATES))]],
        )
    )
    resolved_falsy = sum(
        values["null"] + values["false"]
        for families in report["q3_resolved_falsy"]["states"].values()
        for values in families.values()
    )
    lines.extend(["", f"Reconstructed `null` plus `false` failures: {resolved_falsy}."])
    lines.extend(["", "## Q4 — productive work versus recovery", ""])
    q4 = report["q4_outcomes"]
    lines.extend(
        _markdown_table(
            ["outcome", "n", "%"],
            [[key, value["n"], value["percentage"]] for key, value in q4["outcomes"].items()],
        )
    )
    lines.extend(
        [
            "",
            f"Persisted steps: {q4['persisted_steps']}; observed segments: "
            f"{q4['observed_segments']}; unsegmented persisted steps: "
            f"{q4['unsegmented_persisted_steps']}; unmatched observed segments: "
            f"{q4['unmatched_observed_segments']}.",
            "",
            "Per-task reconciliation mismatches:",
        ]
    )
    mismatches = [item for item in q4["reconciliation"] if item["difference"]]
    for item in mismatches:
        lines.append(
            f"- {item['task_id']}: persisted={item['persisted_steps']}, "
            f"observed={item['observed_segments']}, difference={item['difference']}"
        )
    if not mismatches:
        lines.append("- none")
    lines.append("")
    lines.extend(["## Q5 — revision integrity", ""])
    q5 = report["q5_revision_integrity"]
    lines.append(f"Adjacent revision pairs: {q5['revision_pairs']}. Category counts may overlap.")
    lines.append("")
    lines.extend(
        _markdown_table(
            ["candidate class", "n"],
            [[key, value] for key, value in q5["category_counts"].items()],
        )
    )
    lines.extend(
        [
            "",
            f"Manual-review candidate pairs: {len(q5['manual_review_candidates'])}.",
        ]
    )
    for candidate in q5["manual_review_candidates"]:
        lines.append(
            f"- {candidate['task_id']} versions {candidate['from_version']} "
            f"to {candidate['to_version']}: {', '.join(candidate['categories'])}"
        )
    if not q5["manual_review_candidates"]:
        lines.append("- none")
    lines.extend(["", "## Q6 — failures without stall signals", ""])
    q6 = report["q6_failure_signatures"]
    lines.extend(
        _markdown_table(
            ["signature", "n", "result present", "result absent"],
            [
                [
                    key,
                    value["n"],
                    value["result_present"]["true"],
                    value["result_present"]["false"],
                ]
                for key, value in q6["failure_signatures"].items()
            ],
        )
    )
    positive_strata = [
        shape
        for shape, values in q1["strata"].items()
        if isinstance(values["stalled_minus_clean_seconds"], (int, float))
        and values["stalled_minus_clean_seconds"] > 0
    ]
    lines.extend(
        [
            "",
            "Recommendation evidence: positive eligible strata="
            + (", ".join(positive_strata) if positive_strata else "none")
            + f"; paired repeated-completion loops={q2['paired']}; reconstructed "
            f"`null` plus `false` failures={resolved_falsy}.",
            f"Recommendation: {report['recommendation']}",
            "",
        ]
    )
    return chr(10).join(lines)


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--minimum-events", type=_positive_int, default=5)
    parser.add_argument("--minimum-stratum-size", type=_positive_int, default=5)
    args = parser.parse_args(argv)
    if not args.database.is_file():
        parser.error(f"database must be an existing file: {args.database}")
    report = analyze(
        Database(args.database),
        minimum_events=args.minimum_events,
        minimum_stratum_size=args.minimum_stratum_size,
    )
    output = render_markdown(report) if args.format == "markdown" else render_json(report)
    print(output, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
