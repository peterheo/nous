"""Focused deterministic contracts for the agent-step corpus analyzer.

This lives beside the analyzer rather than under `tests/` because it covers no
`harness/` code: the investigation it belongs to closed on 2026-08-01
(`docs/plans/AGENT_STEP_EFFICIENCY_WORK_SPEC.md`), and the analyzer is a frozen
read-only script in the build record. `testpaths = ["tests"]` keeps it out of
the default suite; run it explicitly if the analyzer is ever re-run:

    .venv/bin/pytest -q build_history/phase5/analysis/test_agent_step_efficiency.py
"""

from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

import pytest

analysis = importlib.import_module("agent_step_efficiency")

BASE_TIME = "2026-08-01T00:00:00Z"


def _task(task_id="task_1", goal="weather", *, status="running", result=None, origin="api"):
    return SimpleNamespace(
        task_id=task_id,
        goal=goal,
        status=status,
        result=result,
        origin=origin,
        spent={"steps": 1},
    )


def _event(seq, task_id, event_type, payload=None, *, second=0):
    return SimpleNamespace(
        event_seq=seq,
        task_id=task_id,
        type=event_type,
        payload=payload or {},
        created_at=f"2026-08-01T00:00:{second:02d}Z",
    )


def _step(
    step_id="step_1",
    *,
    plan_id="plan_1",
    status="active",
    evidence="latest.output.body.value",
    text="criterion",
):
    return SimpleNamespace(
        step_id=step_id,
        plan_id=plan_id,
        description="lookup",
        tools=["web_search"],
        status=status,
        completion_criteria=[{"text": text, "verification": "observational", "evidence": evidence}],
    )


def _action(
    action_id="action_1",
    *,
    step_id="step_1",
    receipt=None,
    updated_at="2026-08-01T00:00:01Z",
    tool_id="web_search",
):
    return SimpleNamespace(
        action_id=action_id,
        step_id=step_id,
        tool_id=tool_id,
        receipt=receipt,
        updated_at=updated_at,
        arguments={"private_argument": "ARGUMENT_SECRET"},
    )


def _corpus(
    tasks, events_by_task=None, actions_by_task=None, plans_by_task=None, steps_by_task=None
):
    events_by_task = events_by_task or {}
    actions_by_task = actions_by_task or {}
    plans_by_task = plans_by_task or {}
    steps_by_task = steps_by_task or {}
    events = [event for values in events_by_task.values() for event in values]
    return analysis.Corpus(
        tasks=tasks,
        events=events,
        events_by_task=events_by_task,
        actions_by_task=actions_by_task,
        plans_by_task=plans_by_task,
        steps_by_task=steps_by_task,
    )


def test_report_never_renders_private_corpus_values():
    task = _task(goal="GOAL_SECRET", result="RESULT_SECRET")
    task_id = task.task_id
    step = _step(text="CRITERION_SECRET")
    action = _action(
        receipt={
            "ok": True,
            "output": {"body": {"value": None, "receipt_secret": "RECEIPT_SECRET"}},
        }
    )
    events = [
        _event(1, task_id, "task_created"),
        _event(
            2,
            task_id,
            "decision_refused",
            {
                "reason": "completion_criteria_failed",
                "step_id": step.step_id,
                "failures": [{"criterion": "CRITERION_SECRET", "detail": "observational evidence"}],
                "private_result": "RESULT_SECRET",
            },
            second=2,
        ),
    ]
    report = analysis.analyze_corpus(
        _corpus(
            [task],
            {task_id: events},
            {task_id: [action]},
            {task_id: []},
            {task_id: [step]},
        ),
        minimum_events=2,
        minimum_stratum_size=1,
    )

    rendered = analysis.render_json(report) + analysis.render_markdown(report)
    for secret in (
        "GOAL_SECRET",
        "RESULT_SECRET",
        "ARGUMENT_SECRET",
        "RECEIPT_SECRET",
        "CRITERION_SECRET",
    ):
        assert secret not in rendered


def test_stratum_threshold_suppresses_underpowered_medians():
    tasks = [_task("task_clean"), _task("task_stalled")]
    events = {
        "task_clean": [
            _event(1, "task_clean", "task_created"),
            _event(2, "task_clean", "task_transition", {"to": "completed"}, second=4),
        ],
        "task_stalled": [
            _event(3, "task_stalled", "task_created"),
            _event(4, "task_stalled", "decision_refused", second=8),
        ],
    }
    report = analysis.analyze_corpus(
        _corpus(tasks, events),
        minimum_events=2,
        minimum_stratum_size=2,
    )

    stratum = report["q1_latency"]["strata"]["weather_lookup"]
    assert stratum["stalled"] == 1
    assert stratum["clean"] == 1
    assert stratum["median_stalled_seconds"] == "insufficient_sample"
    assert stratum["stalled_minus_clean_seconds"] == "insufficient_sample"


def test_goal_classifier_keeps_weather_runs_out_of_generic_web_research():
    weather = _task(goal="What is tomorrow's weather forecast?")
    web_action = _action(tool_id="web_search")
    calendar_action = _action(tool_id="mcp.gcal.create_event")

    assert analysis.classify_goal(weather, [web_action]) == "weather_lookup"
    assert analysis.classify_goal(weather, [calendar_action, web_action]) == "calendar_write"


@pytest.mark.parametrize(
    ("kind", "first_detail", "second_detail"),
    [
        ("bare", "observational evidence", "observational evidence"),
        ("rich", "evidence path absent from the receipt", "another finding"),
        ("mixed", "observational evidence", "evidence path absent from the receipt"),
    ],
)
def test_repeated_refusal_pairs_classify_bare_rich_and_mixed(kind, first_detail, second_detail):
    task_id = f"task_{kind}"
    step_id = f"step_{kind}"

    def refusal(seq, detail):
        return _event(
            seq,
            task_id,
            "decision_refused",
            {
                "reason": "completion_criteria_failed",
                "step_id": step_id,
                "failures": [{"criterion": "criterion", "detail": detail}],
            },
        )

    events = [
        refusal(1, first_detail),
        refusal(2, second_detail),
        _event(
            3,
            task_id,
            "loop_detected",
            {"reason": "repeated_completion_refusal", "step_id": step_id},
        ),
    ]
    report = analysis.analyze_corpus(
        _corpus([_task(task_id)], {task_id: events}),
        minimum_events=1,
        minimum_stratum_size=1,
    )

    assert report["q2_repeated_refusals"]["classification_counts"][kind] == 1


def test_repeated_refusal_pair_without_two_predecessors_is_unpaired():
    task_id = "task_unpaired"
    events = [
        _event(
            1,
            task_id,
            "decision_refused",
            {"reason": "completion_criteria_failed", "step_id": "step_1"},
        ),
        _event(
            2,
            task_id,
            "loop_detected",
            {"reason": "repeated_completion_refusal", "step_id": "step_1"},
        ),
    ]

    report = analysis.analyze_corpus(
        _corpus([_task(task_id)], {task_id: events}),
        minimum_events=1,
        minimum_stratum_size=1,
    )

    assert report["q2_repeated_refusals"]["classification_counts"]["unpaired"] == 1


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, "null"), (False, "false"), ("missing", "absent")],
)
def test_receipt_reconstruction_reports_null_false_and_absent(value, expected):
    task_id = f"task_{expected}"
    receipt = {"ok": True, "output": {"body": {}}}
    if value != "missing":
        receipt["output"]["body"]["value"] = value
    step = _step(step_id=f"step_{expected}")
    events = [
        _event(1, task_id, "task_created"),
        _event(
            2,
            task_id,
            "decision_refused",
            {
                "reason": "completion_criteria_failed",
                "step_id": step.step_id,
                "failures": [{"criterion": "criterion", "detail": "observational evidence"}],
            },
            second=2,
        ),
    ]
    report = analysis.analyze_corpus(
        _corpus(
            [_task(task_id)],
            {task_id: events},
            {
                task_id: [
                    _action(
                        step_id=step.step_id,
                        receipt=receipt,
                        tool_id="other_tool",
                    )
                ]
            },
            {task_id: []},
            {task_id: [step]},
        ),
        minimum_events=1,
        minimum_stratum_size=1,
    )

    states = report["q3_resolved_falsy"]["states"]["weather_lookup"]["http_body"]
    assert states[expected] == 1


def test_outcome_segments_separate_cited_recovery_and_uncited_dispatch():
    tasks = []
    events = {}
    actions = {}
    steps = {}
    for index, outcome in enumerate(("cited", "recovery", "uncited"), start=1):
        task_id = f"task_{outcome}"
        step_id = f"step_{outcome}"
        tasks.append(_task(task_id))
        steps[task_id] = [
            _step(
                step_id=step_id,
                status="completed" if outcome == "cited" else "active",
                evidence="latest.ok" if outcome == "cited" else "latest.output.body.value",
            )
        ]
        actions[task_id] = [
            _action(
                f"action_{outcome}",
                step_id=step_id,
                receipt={"ok": True} if outcome == "cited" else None,
            )
        ]
        events[task_id] = [
            _event(index * 10, task_id, "plan_committed"),
            _event(index * 10 + 1, task_id, "memory_retrieval_completed"),
        ]
        if outcome == "recovery":
            events[task_id].append(
                _event(
                    index * 10 + 2,
                    task_id,
                    "decision_refused",
                    {"reason": "completion_criteria_failed"},
                )
            )
        else:
            events[task_id].append(
                _event(
                    index * 10 + 2,
                    task_id,
                    "action_dispatched",
                    {"action_id": f"action_{outcome}"},
                )
            )

    report = analysis.analyze_corpus(
        _corpus(tasks, events, actions, steps_by_task=steps),
        minimum_events=1,
        minimum_stratum_size=1,
    )
    outcomes = report["q4_outcomes"]["outcomes"]
    assert outcomes["productive_dispatch"]["n"] == 1
    assert outcomes["recovery"]["n"] == 1
    assert outcomes["uncited_dispatch"]["n"] == 1


def test_revision_census_flags_latest_ok_weakening_but_not_unchanged():
    task = _task()
    old = _step(
        step_id="old_step",
        plan_id="plan_1",
        evidence="latest.output.body.results",
    )
    weakened = _step(
        step_id="new_step",
        plan_id="plan_2",
        evidence="latest.ok",
    )
    unchanged_old = _step(
        step_id="unchanged_old",
        plan_id="plan_3",
        evidence="latest.ok",
    )
    unchanged_new = _step(
        step_id="unchanged_new",
        plan_id="plan_4",
        evidence="latest.ok",
    )
    plans = {
        task.task_id: [
            SimpleNamespace(plan_id="plan_1", version=1),
            SimpleNamespace(plan_id="plan_2", version=2),
            SimpleNamespace(plan_id="plan_3", version=3),
            SimpleNamespace(plan_id="plan_4", version=4),
        ]
    }
    steps = {task.task_id: [old, weakened, unchanged_old, unchanged_new]}
    report = analysis.analyze_corpus(
        _corpus([task], plans_by_task=plans, steps_by_task=steps),
        minimum_events=1,
        minimum_stratum_size=1,
    )
    counts = report["q5_revision_integrity"]["category_counts"]
    assert report["q5_revision_integrity"]["revision_pairs"] == 3
    assert counts["evidence_weakened_to_latest_ok"] == 1
    assert counts["no_structural_weakening_found"] >= 1


def test_missing_database_path_is_rejected_before_database_construction(tmp_path):
    path = tmp_path / "missing" / "harness.db"

    with pytest.raises(SystemExit):
        analysis.main(["--database", str(path), "--format", "json"])

    assert not path.exists()


def test_json_and_markdown_render_deterministically():
    report = analysis.analyze_corpus(
        _corpus([_task()], {"task_1": [_event(1, "task_1", "task_created")]}),
        minimum_events=1,
        minimum_stratum_size=1,
    )

    json_first = analysis.render_json(report)
    markdown_first = analysis.render_markdown(report)
    assert json_first == analysis.render_json(report)
    assert markdown_first == analysis.render_markdown(report)
    assert json.loads(json_first) == report


def test_recommendation_counts_only_reconstructed_null_and_false_values():
    q1 = {
        "strata": {
            "weather_lookup": {"stalled_minus_clean_seconds": 10},
        }
    }
    q2 = {
        "paired": 1,
        "classification_counts": {"bare": 1, "rich": 0},
    }
    empty = {state: 0 for state in analysis.Q3_STATES}
    q3 = {
        "states": {
            "weather_lookup": {
                "http_body": {**empty, "absent": 4},
            }
        }
    }

    assert analysis._recommendation(q1, q2, q3) == "evaluate"
    q3["states"]["weather_lookup"]["http_body"]["absent"] = 0
    q3["states"]["weather_lookup"]["http_body"]["null"] = 2
    assert analysis._recommendation(q1, q2, q3) == "specify_falsy_detail"
