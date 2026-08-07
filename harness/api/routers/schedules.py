"""Operator surface for task templates and their schedules."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from harness.api.dependencies import feature_operator_dependency, secret_rejector
from harness.api.models import ScheduleCreate, TemplateCreate
from harness.api.services import Services
from harness.ids import new_id
from harness.store import schedules as schedule_store


def build_router(services: Services) -> APIRouter:
    database = services.database
    settings = services.settings

    require_schedule_operator = feature_operator_dependency(
        lambda: settings.schedules.enabled, disabled_detail="schedules are disabled"
    )
    reject_secret = secret_rejector(database, detail="schedule input rejected by secret policy")
    router = APIRouter(dependencies=[Depends(require_schedule_operator)])

    @router.get("/template")
    async def list_task_templates() -> list[dict[str, Any]]:
        return [asdict(value) for value in schedule_store.list_templates(database)]

    @router.post("/template")
    async def create_task_template(request: TemplateCreate) -> dict[str, Any]:
        reject_secret(request)
        try:
            value = schedule_store.create_template(
                database,
                name=request.name,
                goal_template=request.goal_template,
                purpose=request.purpose,
                budget_overrides=request.budget_overrides,
                budget_defaults=settings.scheduled_budget_snapshot(),
                trace_id=new_id("trace"),
                message_class_id=request.message_class_id,
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return asdict(value)

    @router.delete("/template/{template_id}")
    async def remove_task_template(template_id: str) -> dict[str, Any]:
        try:
            value = schedule_store.remove_template(database, template_id, trace_id=new_id("trace"))
        except schedule_store.TemplateNotFound as error:
            raise HTTPException(status_code=404, detail="template not found") from error
        except schedule_store.TemplateHasLiveSchedules as error:
            raise HTTPException(status_code=409, detail="template has live schedules") from error
        return asdict(value)

    @router.get("/schedule")
    async def list_task_schedules() -> list[dict[str, Any]]:
        return [asdict(value) for value in schedule_store.list_schedules(database)]

    @router.post("/schedule")
    async def create_task_schedule(request: ScheduleCreate) -> dict[str, Any]:
        reject_secret(request)
        try:
            value = schedule_store.create_schedule(
                database,
                template_id=request.template_id,
                cron_expr=request.cron_expr,
                enabled=request.enabled,
                overlap_policy=request.overlap_policy,
                trace_id=new_id("trace"),
            )
        except schedule_store.TemplateNotFound as error:
            raise HTTPException(status_code=404, detail="template not found") from error
        except (ValueError, sqlite3.IntegrityError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return asdict(value)

    @router.delete("/schedule/{schedule_id}")
    async def remove_task_schedule(schedule_id: str) -> dict[str, Any]:
        try:
            value = schedule_store.remove_schedule(database, schedule_id, trace_id=new_id("trace"))
        except schedule_store.ScheduleNotFound as error:
            raise HTTPException(status_code=404, detail="schedule not found") from error
        return asdict(value)

    @router.post("/schedule/{schedule_id}/enable")
    async def enable_task_schedule(schedule_id: str) -> dict[str, Any]:
        try:
            return asdict(
                schedule_store.set_enabled(database, schedule_id, True, trace_id=new_id("trace"))
            )
        except schedule_store.ScheduleNotFound as error:
            raise HTTPException(status_code=404, detail="schedule not found") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/schedule/{schedule_id}/disable")
    async def disable_task_schedule(schedule_id: str) -> dict[str, Any]:
        try:
            return asdict(
                schedule_store.set_enabled(database, schedule_id, False, trace_id=new_id("trace"))
            )
        except schedule_store.ScheduleNotFound as error:
            raise HTTPException(status_code=404, detail="schedule not found") from error

    return router
