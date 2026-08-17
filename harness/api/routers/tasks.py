"""Agent-task creation, inspection, and the human confirmation act."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from harness.api.dependencies import require_operator_context
from harness.api.models import TaskConfirm, TaskCreate, TaskReply, TaskSessionCreate
from harness.api.services import Services
from harness.ids import new_id
from harness.store import sessions, tasks


def _serialize_detail(value: Any) -> Any:
    if hasattr(value, "__dataclass_fields__"):
        return asdict(value)
    if isinstance(value, list):
        return [asdict(item) for item in value]
    return value


def build_router(services: Services) -> APIRouter:
    database = services.database
    settings = services.settings
    router = APIRouter()

    @router.post("/task")
    async def create_task(request: TaskCreate, http_request: Request) -> dict[str, Any]:
        if not settings.agent.enabled:
            raise HTTPException(status_code=403, detail="agent mode is disabled")
        if request.project_id is not None:
            # Binding a task to a source tree is a management act. The route is
            # companion-classed for ordinary task creation and this field is
            # not part of that classing.
            if getattr(http_request.state, "companion", False):
                raise HTTPException(status_code=403, detail="project_id is operator-only")
            if not settings.code.enabled:
                raise HTTPException(status_code=409, detail="code capability is disabled")
        try:
            value = tasks.create(
                database,
                goal=request.goal,
                session_id=request.session_id,
                project_id=request.project_id,
                budgets=settings.agent.budget_snapshot(),
                trace_id=new_id("trace"),
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return asdict(value)

    @router.post("/task-session")
    async def create_task_session(
        request: TaskSessionCreate | None = None,
    ) -> dict[str, Any]:
        """Open a conversation, or resume the one last spoken in.

        Resuming is opt-in: `prior_session_context` is scoped to a session, so
        defaulting to resume would widen what every caller inherits. The shell
        asks for it because relaunching a terminal is not a new conversation.
        """
        if request is not None and request.resume:
            existing = sessions.most_recent(database)
            if existing is not None:
                return {"session_id": existing.session_id, "resumed": True}
        return {"session_id": sessions.create(database).session_id, "resumed": False}

    @router.get("/task/{task_id}")
    async def get_task(task_id: str) -> dict[str, Any]:
        try:
            detail = tasks.task_detail(database, task_id)
        except tasks.TaskNotFound as error:
            raise HTTPException(status_code=404, detail="task not found") from error
        return {key: _serialize_detail(value) for key, value in detail.items()}

    @router.get("/tasks")
    async def list_tasks(status: str | None = None) -> list[dict[str, Any]]:
        try:
            return [asdict(value) for value in tasks.list_all(database, status=status)]
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    # Confirmation is *the* human act in the design: a tool execution must
    # never be able to authorize the action it is part of.
    @router.post("/task/{task_id}/confirm", dependencies=[Depends(require_operator_context)])
    async def confirm_task(task_id: str, request: TaskConfirm) -> dict[str, Any]:
        try:
            return asdict(
                tasks.confirm_action(database, task_id, request.action_id, trace_id=new_id("trace"))
            )
        except (tasks.TaskNotFound, tasks.ActionNotFound) as error:
            raise HTTPException(status_code=404, detail="task or action not found") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/task/{task_id}/reply")
    async def reply_task(task_id: str, request: TaskReply) -> dict[str, Any]:
        try:
            return asdict(tasks.reply(database, task_id, request.answer, trace_id=new_id("trace")))
        except tasks.TaskNotFound as error:
            raise HTTPException(status_code=404, detail="task not found") from error
        except (ValueError, tasks.IllegalTransition) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/task/{task_id}/cancel")
    async def cancel_task(task_id: str) -> dict[str, Any]:
        try:
            value = tasks.cancel(database, task_id, trace_id=new_id("trace"))
        except tasks.TaskNotFound as error:
            raise HTTPException(status_code=404, detail="task not found") from error
        except tasks.IllegalTransition as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return asdict(value)

    return router
