"""Startup reconciliation for non-terminal agent tasks."""

from __future__ import annotations

from pathlib import Path

from harness.ids import new_id
from harness.store import tasks
from harness.store.db import Database


def reconcile(database: Database, *, workspace: str | Path, registry=None) -> int:
    workspace_path = Path(workspace).expanduser().resolve()
    reconciled = 0
    for task in tasks.list_all(database):
        if task.status in tasks.TERMINAL_STATUSES:
            continue
        trace_id = new_id("trace")
        if tasks.is_past_deadline(task):
            tasks.write_checkpoint(
                database, task.task_id, reason="read_interval", trace_id=trace_id
            )
            tasks.force_expire(
                database,
                task.task_id,
                trace_id=trace_id,
                result=tasks.partial_result(database, task.task_id, "deadline exceeded at startup"),
            )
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
            if action.requires_confirmation and action.confirmed_at is None:
                # A confirmation request is durable and must survive restart untouched.
                decision = "awaiting_confirmation"
            elif action.tool_id == "write_file":
                target = workspace_path / action.arguments["path"]
                try:
                    observed_hash = (
                        tasks.content_hash(target.read_bytes()) if target.is_file() else None
                    )
                except OSError:
                    observed_hash = None
                if observed_hash == action.intent_hash:
                    tasks.complete_action(
                        database,
                        action.action_id,
                        receipt={
                            "error": None,
                            "ok": True,
                            "output": {
                                "path": action.arguments["path"],
                                "bytes": len(action.arguments["content"].encode("utf-8")),
                                "sha256": observed_hash,
                                "reconciled": True,
                            },
                            "tool_id": "write_file",
                            "truncated": False,
                        },
                        ok=True,
                        trace_id=trace_id,
                        side_effect=True,
                    )
                    decision = "write_completed_from_intent_hash"
                else:
                    tasks.complete_action(
                        database,
                        action.action_id,
                        receipt={
                            "error": "interrupted_before_effect",
                            "ok": False,
                            "output": None,
                            "tool_id": "write_file",
                            "truncated": False,
                        },
                        ok=False,
                        trace_id=trace_id,
                    )
                    decision = "write_failed_no_matching_effect"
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
                    receipt={
                        "error": "interrupted",
                        "ok": False,
                        "output": None,
                        "tool_id": action.tool_id,
                        "truncated": False,
                    },
                    ok=False,
                    trace_id=trace_id,
                )
                decision = "read_action_failed_for_retry"
        elif task.status == "waiting_for_tool":
            tasks.transition(database, task.task_id, "running", trace_id=trace_id)
            decision = "cleared_orphan_wait"

        current = tasks.get(database, task.task_id)
        if (
            current.status in {"queued", "planning", "running"}
            and current.pending_action_id is None
        ):
            tasks.enqueue_step(database, current.task_id, trace_id=trace_id)
            decision += "_resumed"
        elif current.status == "waiting_for_external_condition":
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
