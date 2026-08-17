"""Startup reconciliation for non-terminal agent tasks."""

from __future__ import annotations

from pathlib import Path

from harness.agent.execution import expire_with_partial_result
from harness.ids import new_id
from harness.store import code_projects, graph_checkpoints, tasks
from harness.store.db import Database
from harness.tools.code import MUTATING_FILE_TOOLS
from harness.tools.receipts import receipt_envelope


def reconcile(
    database: Database,
    *,
    workspace: str | Path,
    registry=None,
    task_id: str | None = None,
    enqueue: bool = True,
) -> int:
    """Reconcile all live tasks, or one task during an in-process job retry."""
    workspace_path = Path(workspace).expanduser().resolve()
    reconciled = 0
    candidates = [tasks.get(database, task_id)] if task_id is not None else tasks.list_all(database)
    for task in candidates:
        if task.status in tasks.TERMINAL_STATUSES:
            continue
        trace_id = new_id("trace")
        if tasks.is_past_deadline(task):
            expire_with_partial_result(
                database, task, trace_id=trace_id, summary="deadline exceeded at startup"
            )
            graph_checkpoints.delete_thread(database, task.task_id)
            tasks.record_event(
                database,
                task.task_id,
                trace_id=trace_id,
                event_type="task_reconciled",
                payload={"decision": "expired"},
            )
            reconciled += 1
            continue

        decision = "unchanged"
        if task.pending_action_id is not None:
            action = tasks.get_action(database, task.pending_action_id)
            if action.batch_id is not None:
                batch = tasks.list_action_batch(database, action.action_id)
                tasks.complete_action_batch(
                    database,
                    action.batch_id,
                    results={
                        member.action_id: {
                            "receipt": receipt_envelope(
                                tool_id=member.tool_id,
                                ok=False,
                                error="interrupted",
                            ),
                            "ok": False,
                        }
                        for member in batch
                    },
                    trace_id=trace_id,
                )
                decision = "parallel_read_batch_failed_for_retry"
            elif action.requires_confirmation and action.confirmed_at is None:
                # A confirmation request is durable and must survive restart untouched.
                decision = "awaiting_confirmation"
            elif action.tool_id in MUTATING_FILE_TOOLS:
                # The root the write was validated against, not the workspace:
                # a project task's file landed in its project tree, and looking
                # for it under [workspace].root would reconcile every one of
                # them as "never happened".
                project = code_projects.enabled_for_task(database, task.task_id)
                root = project.root if project is not None else workspace_path
                target = root / action.arguments["path"]
                try:
                    observed = target.read_bytes() if target.is_file() else None
                except OSError:
                    observed = None
                observed_hash = None if observed is None else tasks.content_hash(observed)
                if observed_hash == action.intent_hash:
                    tasks.complete_action(
                        database,
                        action.action_id,
                        receipt=receipt_envelope(
                            tool_id=action.tool_id,
                            ok=True,
                            output={
                                "path": action.arguments["path"],
                                # Measured from the file, not from the arguments:
                                # `edit_file` carries no full content to size, and
                                # the file is the thing the hash just matched.
                                "bytes": len(observed or b""),
                                "sha256": observed_hash,
                                "reconciled": True,
                            },
                        ),
                        ok=True,
                        trace_id=trace_id,
                    )
                    decision = "write_completed_from_intent_hash"
                else:
                    tasks.complete_action(
                        database,
                        action.action_id,
                        receipt=receipt_envelope(
                            tool_id=action.tool_id,
                            ok=False,
                            error="interrupted_before_effect",
                        ),
                        ok=False,
                        trace_id=trace_id,
                    )
                    decision = "write_failed_no_matching_effect"
            elif action.tool_id == "run_command":
                # §6.7. A command's effects are unknown after a crash: it may
                # have run to completion, partly, or not at all, and unlike a
                # write there is no intent hash to compare the tree against.
                # Say so rather than guessing, and never re-run it -- the spec
                # is `max_retries = 0` because a second `git commit` or a
                # second migration is not the same as one.
                tasks.complete_action(
                    database,
                    action.action_id,
                    receipt=receipt_envelope(
                        tool_id=action.tool_id,
                        ok=False,
                        error="ambiguous_execution",
                    ),
                    ok=False,
                    trace_id=trace_id,
                )
                decision = "command_ambiguous_after_restart"
            elif (
                registry is not None
                and registry.get(action.tool_id) is not None
                and registry.get(action.tool_id).receipt_class == "verifiable"
                and registry.get(action.tool_id).side_effect_level == "external"
            ):
                tasks.park_for_reconciliation(database, action.action_id, trace_id=trace_id)
                decision = "external_verifiable_parked_for_reconciliation"
            elif (
                registry is not None
                and registry.get(action.tool_id) is not None
                and registry.get(action.tool_id).receipt_class == "fire_and_forget"
            ):
                tasks.route_external_ambiguity(database, action.action_id, trace_id=trace_id)
                decision = "fire_and_forget_ambiguity_routed"
            elif tasks.get_external_call(database, action.action_id) is not None:
                tasks.route_external_ambiguity(database, action.action_id, trace_id=trace_id)
                decision = "unavailable_external_tool_routed_to_user"
            else:
                tasks.complete_action(
                    database,
                    action.action_id,
                    receipt=receipt_envelope(
                        tool_id=action.tool_id,
                        ok=False,
                        error="interrupted",
                    ),
                    ok=False,
                    trace_id=trace_id,
                )
                decision = "read_action_failed_for_retry"
        elif task.status == "waiting_for_tool":
            tasks.transition(database, task.task_id, "running", trace_id=trace_id)
            decision = "cleared_orphan_wait"

        current = tasks.get(database, task.task_id)
        if enqueue and (
            current.status in {"queued", "planning", "running"}
            and current.pending_action_id is None
        ):
            tasks.enqueue_step(database, current.task_id, trace_id=trace_id)
            decision += "_resumed"
        elif enqueue and current.status == "waiting_for_external_condition":
            tasks.enqueue_step(database, current.task_id, trace_id=trace_id)
            decision += "_reconciliation_enqueued"
        tasks.record_event(
            database,
            task.task_id,
            trace_id=trace_id,
            event_type="task_reconciled",
            payload={"decision": decision},
        )
        reconciled += 1
    return reconciled
