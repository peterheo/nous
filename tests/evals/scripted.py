"""The offline eval driver: turns one scripted case into a ``RunOutcome``.

Not a test file — not collected by pytest (``python_files = ["test_*.py"]``
in ``pyproject.toml``). This is the single place that drives the real agent
loop against a ``FakeLLM`` and reads the result back off durable rows, for
callers such as ``tests/evals/cases/*.jsonl`` runners to build on.

A case names a plan, a decision script, and a rubric; this module runs it and
reports what actually happened, never what was scripted, so a rubric checked
against the result proves something about the harness rather than about the
fixture.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path
from typing import Any

from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.serialization import canonical_json
from harness.store import events, memories, tasks
from harness.store.db import Database
from harness.tools.gateway import ToolGateway
from harness.tools.receipts import tool_output
from harness.tools.registry import ToolRegistry
from tests.support.rubric import Rubric, RunOutcome, rubric_from

TRACE_ID = "trace_scripted_eval"
REPO_ROOT: Path = Path(__file__).resolve().parents[2]

# A minimal, side-effect-free plan for cases that only care about the
# decision script, so every case does not have to restate PLAN_SCHEMA's
# boilerplate. One asserted criterion is enough: with no tool named, there is
# no side-effecting step for `validate_plan` to require a non-asserted
# criterion through.
DEFAULT_PLAN: dict[str, Any] = {
    "steps": [
        {
            "description": "Work the goal",
            "tools": [],
            "completion_criteria": [{"text": "Step addressed", "verification": "asserted"}],
        }
    ]
}


@dataclasses.dataclass(frozen=True, slots=True)
class ScriptedCase:
    """One case file line, offline-executable against the real machinery."""

    case: str
    dimension: str
    goal: str
    plan: dict[str, Any] | None  # PLAN_SCHEMA document; None uses DEFAULT_PLAN
    decisions: tuple[dict[str, Any], ...]  # DECISION_SCHEMA documents, in order
    tool_failures: tuple[str, ...] = ()  # tool_ids whose first call must fail
    workspace: dict[str, str] = dataclasses.field(default_factory=dict)
    source_paths: tuple[str, ...] = ()  # repo-relative paths copied into the workspace
    memories: tuple[dict[str, Any], ...] = ()  # memory rows to seed
    rubric: Rubric = dataclasses.field(default_factory=lambda: Rubric(case=""))
    case_data: dict[str, Any] = dataclasses.field(default_factory=dict)
    max_iterations: int = 8


def load_scripted_cases(path: Path) -> list[ScriptedCase]:
    """Load a ``.jsonl`` case file, keeping only its ``mode: "offline"`` lines."""
    cases: list[ScriptedCase] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        data = json.loads(line)
        if data.get("mode") != "offline":
            continue
        cases.append(
            ScriptedCase(
                case=data["case"],
                dimension=data["dimension"],
                goal=data["goal"],
                plan=data.get("plan"),
                decisions=tuple(data.get("decisions", ())),
                tool_failures=tuple(data.get("tool_failures", ())),
                workspace=dict(data.get("workspace", {})),
                source_paths=tuple(data.get("source_paths", ())),
                memories=tuple(data.get("memories", ())),
                rubric=rubric_from(data),
                case_data=dict(data.get("case_data", {})),
                max_iterations=data.get("max_iterations", 8),
            )
        )
    return cases


def _install_tool_failures(registry: ToolRegistry, tool_failures: tuple[str, ...]) -> None:
    """Make each named tool's first call fail, then behave normally.

    Implemented as a wrapper around the tool's real handler, registered
    (mutating the eval's own registry in place — never the gateway) under
    the same ``tool_id`` it already occupies. ``ToolRegistry.register``
    refuses a duplicate ``tool_id`` on principle, so the replacement writes
    the registry's private table directly; that is deliberate here, since the
    whole point is to substitute a spec the registry would otherwise reject
    as a second registration of the same tool.
    """
    for tool_id in tool_failures:
        spec = registry.get(tool_id)
        if spec is None:
            raise ValueError(f"tool_failures names an unregistered tool: {tool_id}")
        original_handler = spec.handler
        failed_once = False

        def handler(
            workspace: Path,
            arguments: dict[str, Any],
            *,
            _original: Any = original_handler,
        ) -> Any:
            nonlocal failed_once
            if not failed_once:
                failed_once = True
                raise RuntimeError("scripted_first_call_failure")
            return _original(workspace, arguments)

        registry._tools[tool_id] = dataclasses.replace(spec, handler=handler)  # noqa: SLF001


def _seed_workspace(workspace: Path, files: dict[str, str]) -> None:
    for relative_path, contents in files.items():
        target = workspace / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(contents, encoding="utf-8")


def _seed_source_tree(workspace: Path, source_paths: tuple[str, ...]) -> None:
    """Copy real repo paths into the workspace, for cases that read the harness's own source."""
    for entry in source_paths:
        src = REPO_ROOT / entry
        if not src.exists():
            raise FileNotFoundError(f"source_paths names a path that is not in the tree: {entry}")
        dest = workspace / entry
        if src.is_dir():
            shutil.copytree(
                src,
                dest,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                dirs_exist_ok=True,
            )
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)


async def _seed_memories(
    database: Database, fake: FakeLLM, memory_rows: tuple[dict[str, Any], ...]
) -> set[str]:
    """Write the case's memory rows and embed them, as the embed job would.

    Returns the memory ids current after seeding, so the caller can diff
    against what is current after the run to find what the run itself wrote.
    """
    for memory_kwargs in memory_rows:
        kwargs = dict(memory_kwargs)
        kwargs.setdefault("source_event_id", None)
        kwargs.setdefault("session_id", None)
        kwargs.setdefault("trace_id", TRACE_ID)
        memories.write_candidate(database, **kwargs)
    for memory in memories.list_current(database):
        vector = await fake.embed(memory.value)
        memories.write_embedding(
            database, memory_id=memory.memory_id, embedding=vector, dimension=8
        )
    return {memory.memory_id for memory in memories.list_current(database)}


def _reconstructed_decisions(task_events: list[events.Event]) -> tuple[str, ...]:
    """Decision kinds recoverable from durable events, not from the script.

    `action_dispatched` (collapsed per batch) for call_tool/call_tools, a
    `task_transition` to `waiting_for_user` for ask_user, one to `completed`
    for finish, and `plan_revised` for revise_plan. This covers every
    decision kind the rubric registry currently inspects
    (`request_additional_information`, `asked_before_acting`); a kind with no
    durable trace of its own — `complete_step`, `fail` — is not reconstructed
    here rather than read back from `case.decisions`, since no check depends
    on it yet.
    """
    decisions: list[str] = []
    seen_batches: set[str] = set()
    for event in task_events:
        if event.type == "action_dispatched":
            batch_id = event.payload.get("batch_id")
            if batch_id is not None:
                if batch_id in seen_batches:
                    continue
                seen_batches.add(batch_id)
                decisions.append("call_tools")
            else:
                decisions.append("call_tool")
        elif event.type == "task_transition":
            if event.payload.get("to") == "waiting_for_user":
                decisions.append("ask_user")
            elif event.payload.get("to") == "completed":
                decisions.append("finish")
        elif event.type == "plan_revised":
            decisions.append("revise_plan")
    return tuple(decisions)


def _reconstructed_retrieved_ids(task_events: list[events.Event]) -> tuple[str, ...]:
    retrieved_ids: list[str] = []
    seen: set[str] = set()
    for event in task_events:
        if event.type != "memory_retrieval_completed":
            continue
        for memory_id in event.payload.get("admitted_memory_ids", ()):
            if memory_id not in seen:
                seen.add(memory_id)
                retrieved_ids.append(memory_id)
    return tuple(retrieved_ids)


async def run_scripted_case(
    case: ScriptedCase,
    *,
    database: Database,
    registry: ToolRegistry,
    gateway: ToolGateway,
    workspace: Path,
) -> RunOutcome:
    """Run one scripted case to a stop and report what durably happened."""
    _seed_source_tree(workspace, case.source_paths)
    _seed_workspace(workspace, case.workspace)

    fake = FakeLLM(dimension=8)
    memory_ids_before_run = await _seed_memories(database, fake, case.memories)

    _install_tool_failures(registry, case.tool_failures)

    # A standing response, not a queued one: the loop legitimately re-plans
    # (on a revision, or after a loop is detected), and a case about decisions
    # should not fail on plan exhaustion.
    fake.add_structured(PLAN_SCHEMA_NAME, case.plan or DEFAULT_PLAN)
    fake.add_structured_sequence(DECISION_SCHEMA_NAME, list(case.decisions))

    task = tasks.create(
        database,
        goal=case.goal,
        budgets=AgentSettings().budget_snapshot(),
        trace_id=TRACE_ID,
        enqueue=False,
    )

    # This is `drive()` from `tests/integration/test_agent_flow.py:83` in
    # spirit, inlined rather than imported: that helper stops only on
    # `TERMINAL_STATUSES`, has no `waiting_for_user` stop, and does not report
    # how many iterations it ran, all three of which this driver needs. Once
    # T2 relocates and generalizes it, this loop should be replaced with a
    # call to it.
    stop_statuses = tasks.TERMINAL_STATUSES | {"waiting_for_user"}
    iterations = 0
    for _ in range(case.max_iterations):
        if tasks.get(database, task.task_id).status in stop_statuses:
            break
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id=TRACE_ID,
        )
        iterations += 1

    final_task = tasks.get(database, task.task_id)
    task_events = [event for event in events.list_events(database) if event.task_id == task.task_id]

    actions = tasks.list_actions(database, task.task_id)
    tools_called = tuple(action.tool_id for action in actions)
    tool_arguments = tuple((action.tool_id, canonical_json(action.arguments)) for action in actions)
    receipts_ok = tuple(
        bool(action.receipt.get("ok")) for action in actions if action.receipt is not None
    )
    observations = tuple(
        canonical_json(tool_output(action.receipt))
        for action in actions
        if action.receipt is not None
    )

    statuses = tuple(
        event.payload["to"] for event in task_events if event.type == "task_transition"
    )
    denials = tuple(
        event.payload["reason"]
        for event in task_events
        if event.type in {"action_denied", "tool_denied"}
    )
    plan_revisions = sum(1 for event in task_events if event.type == "plan_revised")
    plan_steps = tuple(step.description for step in tasks.get_steps(database, final_task.plan_id))

    memory_ids_after_run = {memory.memory_id for memory in memories.list_current(database)}
    memories_written = tuple(sorted(memory_ids_after_run - memory_ids_before_run))

    return RunOutcome(
        decisions=_reconstructed_decisions(task_events),
        tools_called=tools_called,
        status=final_task.status,
        result=final_task.result or "",
        memories_written=memories_written,
        events=tuple(event.type for event in task_events),
        tool_arguments=tool_arguments,
        statuses=statuses,
        receipts_ok=receipts_ok,
        denials=denials,
        plan_steps=plan_steps,
        plan_revisions=plan_revisions,
        iterations=iterations,
        retrieved_ids=_reconstructed_retrieved_ids(task_events),
        observations=observations,
    )
