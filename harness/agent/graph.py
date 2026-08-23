"""Wiring for one durable agent iteration. Node bodies live in
`harness/agent/nodes/`; this module is the graph's shape and nothing else."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langgraph.graph import END, START, StateGraph

from harness.agent.checkpoint import NousSQLiteSaver
from harness.agent.nodes.completion import (
    commit_step_completion,
    evaluate_completion,
    refuse_complete_step,
    refuse_completion,
)
from harness.agent.nodes.decision import (
    decide,
    deny_step_not_active,
    dispatch_decision,
    prepare_decision,
    record_decision_failure,
)
from harness.agent.nodes.dispatch import (
    deny_tool_decision,
    dispatch_action,
    execute_dispatched_action,
    prepare_dispatch,
    repeat_guard,
    tool_admission,
)
from harness.agent.nodes.lifecycle import (
    ask_user,
    budget_guard,
    complete_task,
    error,
    fail_task,
    graph_end,
    load_task,
    refuse_finish,
)
from harness.agent.nodes.parallel import (
    _fanout_parallel_actions,
    dispatch_parallel_actions,
    execute_parallel_action,
    finalize_parallel_actions,
    parallel_tool_admission,
)
from harness.agent.nodes.planning import plan_task, revise_plan, revise_plan_gate, select_step
from harness.agent.nodes.reconciliation import (
    load_pending_action,
    record_external_verdict,
    verify_external_action,
)
from harness.agent.nodes.retrieval import load_context, load_observations, retrieve_context_parallel
from harness.agent.nodes.state import IterationDeps, IterationState  # noqa: F401
from harness.agent.nodes.state import route as _route
from harness.store.db import Database


def _wire(
    graph: StateGraph,
    source: str,
    routes: dict[str, str],
) -> None:
    normalized = {
        route: "graph_end" if destination == END else destination
        for route, destination in routes.items()
    }
    graph.add_conditional_edges(source, _route, normalized | {"__error__": "error"})


def _build_graph(checkpointer=None):
    """Compile the graph with an optional persistence adapter."""
    graph = StateGraph(IterationState)
    nodes = {
        "load_task": load_task,
        "budget_guard": budget_guard,
        "load_pending_action": load_pending_action,
        "verify_external_action": verify_external_action,
        "record_external_verdict": record_external_verdict,
        "load_context": load_context,
        "retrieve_context_parallel": retrieve_context_parallel,
        "plan_task": plan_task,
        "load_observations": load_observations,
        "select_step": select_step,
        "prepare_decision": prepare_decision,
        "decide": decide,
        "record_decision_failure": record_decision_failure,
        "dispatch_decision": dispatch_decision,
        "deny_step_not_active": deny_step_not_active,
        "parallel_tool_admission": parallel_tool_admission,
        "tool_admission": tool_admission,
        "repeat_guard": repeat_guard,
        "prepare_dispatch": prepare_dispatch,
        "dispatch_action": dispatch_action,
        "execute_dispatched_action": execute_dispatched_action,
        "dispatch_parallel_actions": dispatch_parallel_actions,
        "execute_parallel_action": execute_parallel_action,
        "finalize_parallel_actions": finalize_parallel_actions,
        "deny_tool_decision": deny_tool_decision,
        "refuse_complete_step": refuse_complete_step,
        "evaluate_completion": evaluate_completion,
        "refuse_completion": refuse_completion,
        "commit_step_completion": commit_step_completion,
        "revise_plan_gate": revise_plan_gate,
        "ask_user": ask_user,
        "refuse_finish": refuse_finish,
        "complete_task": complete_task,
        "revise_plan": revise_plan,
        "fail_task": fail_task,
        "error": error,
        "graph_end": graph_end,
    }
    for name, function in nodes.items():
        graph.add_node(name, function)
    graph.add_edge(START, "load_task")
    _wire(graph, "load_task", {"end": END, "ok": "budget_guard"})
    _wire(
        graph,
        "budget_guard",
        {"end": END, "pending_action": "load_pending_action", "ok": "load_context"},
    )
    _wire(
        graph,
        "load_pending_action",
        {
            "verify_external": "verify_external_action",
            "end": END,
        },
    )
    _wire(
        graph,
        "verify_external_action",
        {
            "verify_unavailable": END,
            "pending": END,
            "resolved": "record_external_verdict",
        },
    )
    _wire(graph, "record_external_verdict", {"ok": END})
    _wire(
        graph,
        "load_context",
        {
            "plan": "retrieve_context_parallel",
            "running": "retrieve_context_parallel",
            "end": END,
        },
    )
    _wire(
        graph,
        "retrieve_context_parallel",
        {"plan": "plan_task", "running": "load_observations"},
    )
    _wire(graph, "plan_task", {"ok": END})
    _wire(
        graph,
        "load_observations",
        {"revise": "revise_plan", "fail": "fail_task", "ok": "select_step"},
    )
    _wire(graph, "select_step", {"ok": "prepare_decision"})
    _wire(graph, "prepare_decision", {"ok": "decide"})
    _wire(
        graph,
        "decide",
        {"invalid": "record_decision_failure", "decided": "dispatch_decision"},
    )
    _wire(graph, "record_decision_failure", {"ok": END})
    _wire(
        graph,
        "dispatch_decision",
        {
            "call_tool": "tool_admission",
            "call_tools": "parallel_tool_admission",
            "deny_step_not_active": "deny_step_not_active",
            "complete_step": "evaluate_completion",
            "refuse_complete_step": "refuse_complete_step",
            "revise_plan": "revise_plan_gate",
            "ask_user": "ask_user",
            "finish": "complete_task",
            "refuse_finish": "refuse_finish",
            "fail": "fail_task",
        },
    )
    _wire(graph, "deny_step_not_active", {"ok": END})
    _wire(
        graph,
        "parallel_tool_admission",
        {
            "deny": "deny_tool_decision",
            "revise": "revise_plan",
            "fail": "fail_task",
            "ok": "dispatch_parallel_actions",
        },
    )
    graph.add_conditional_edges(
        "dispatch_parallel_actions",
        _fanout_parallel_actions,
        ["execute_parallel_action", "error", "graph_end"],
    )
    graph.add_edge("execute_parallel_action", "finalize_parallel_actions")
    _wire(graph, "finalize_parallel_actions", {"ok": END})
    _wire(graph, "tool_admission", {"deny": "deny_tool_decision", "ok": "repeat_guard"})
    _wire(
        graph,
        "repeat_guard",
        {"revise": "revise_plan", "fail": "fail_task", "ok": "prepare_dispatch"},
    )
    _wire(
        graph,
        "prepare_dispatch",
        {"deny": "deny_tool_decision", "fail": "fail_task", "ok": "dispatch_action"},
    )
    _wire(
        graph,
        "dispatch_action",
        {
            "deny": "deny_tool_decision",
            "replay": END,
            "ok": "execute_dispatched_action",
        },
    )
    _wire(graph, "execute_dispatched_action", {"ok": END})
    _wire(graph, "deny_tool_decision", {"ok": END})
    _wire(graph, "refuse_complete_step", {"ok": END})
    _wire(
        graph,
        "evaluate_completion",
        {"failures": "refuse_completion", "ok": "commit_step_completion"},
    )
    _wire(
        graph,
        "refuse_completion",
        {"revise": "revise_plan", "fail": "fail_task", "ok": END},
    )
    _wire(graph, "commit_step_completion", {"ok": END})
    _wire(
        graph,
        "revise_plan_gate",
        {"exhausted": "fail_task", "ok": "revise_plan"},
    )
    _wire(graph, "ask_user", {"ok": END})
    _wire(graph, "refuse_finish", {"ok": END})
    _wire(graph, "complete_task", {"ok": END})
    _wire(graph, "revise_plan", {"ok": END})
    _wire(graph, "fail_task", {"ok": END})
    graph.add_edge("error", END)
    graph.add_edge("graph_end", END)
    return graph.compile(checkpointer=checkpointer)


@dataclass(frozen=True, slots=True)
class IterationRuntime:
    """The compiled graph for one database and the saver it writes through.

    Compiling is not free and the graph is stateless between invocations, so
    it is reused; the point of holding the saver alongside it is that there is
    exactly one serializer per database. Building a second saver to prepare or
    delete a thread would leave two objects believing they own the same
    checkpoint rows.
    """

    database: Database
    saver: NousSQLiteSaver
    graph: Any


# Production has one database. The bound exists so a long test session cannot
# accumulate a runtime per temporary database; `clear_runtimes` is the explicit
# release used when a test simulates a process restart.
_MAX_RUNTIMES = 8
_RUNTIMES: dict[Database, IterationRuntime] = {}


def runtime_for(database: Database) -> IterationRuntime:
    """Return the durable Stage 2 runtime bound to one Nous database."""
    existing = _RUNTIMES.get(database)
    if existing is not None:
        return existing
    if len(_RUNTIMES) >= _MAX_RUNTIMES:
        del _RUNTIMES[next(iter(_RUNTIMES))]
    saver = NousSQLiteSaver(database)
    runtime = IterationRuntime(
        database=database, saver=saver, graph=_build_graph(checkpointer=saver)
    )
    _RUNTIMES[database] = runtime
    return runtime


def clear_runtimes() -> None:
    """Drop every cached runtime, as a process restart would."""
    _RUNTIMES.clear()
