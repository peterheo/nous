"""Operator surface for registering and policing code project roots.

Registration is Phase 13's ratification act (§6.1): the row this writes is
what authorizes a task to mutate files inside a directory. Every route here is
operator-only and stays out of `COMPANION_ROUTES` — a device may not decide
which directories the system can edit, and `tests/security/test_companion_scope.py`
proves it by deriving the operator set from the live app rather than a list
anyone has to remember to update.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

import harness
from harness.api.dependencies import feature_operator_dependency, secret_rejector
from harness.api.models import CodeProjectCreate, CodeProjectEnable
from harness.api.services import Services
from harness.ids import new_id
from harness.store import code_projects, events
from harness.store.db import transaction
from harness.tools import vcs


def build_router(services: Services) -> APIRouter:
    database = services.database
    settings = services.settings

    require_code_operator = feature_operator_dependency(
        lambda: settings.code.enabled, disabled_detail="code capability is disabled"
    )
    reject_secret = secret_rejector(database, detail="project input rejected by secret policy")
    router = APIRouter(dependencies=[Depends(require_code_operator)])

    def forbidden_roots() -> tuple[Path, ...]:
        """The three deployment paths §6.1 names, plus anything containing them.

        Supplied by the caller and enforced in the store, so a second caller
        appearing later cannot skip the check. The *deployed* source tree is
        forbidden rather than this repository as a concept: a checkout of it
        elsewhere is exactly what Phase 13 exists to let Nous work on, and
        promotion from that checkout stays a manual operator act (§0.1).
        """
        roots = [Path(harness.__file__).resolve().parent.parent, database.path.resolve().parent]
        if settings.credentials.file_root:
            roots.append(Path(settings.credentials.file_root))
        return tuple(roots)

    @router.get("/code/projects")
    async def list_code_projects() -> list[dict[str, Any]]:
        return [asdict(project) for project in code_projects.list_projects(database)]

    @router.post("/code/projects")
    async def register_code_project(request: CodeProjectCreate) -> dict[str, Any]:
        reject_secret(request)
        try:
            project = code_projects.register(
                database,
                name=request.name,
                root_path=request.root_path,
                purpose=request.purpose,
                protected_globs=tuple(request.protected_globs) or None,
                forbidden_roots=forbidden_roots(),
                trace_id=new_id("trace"),
            )
        except code_projects.RootRejected as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return asdict(project)

    @router.post("/code/projects/{project_id}/enable")
    async def set_code_project_enabled(
        project_id: str, request: CodeProjectEnable
    ) -> dict[str, Any]:
        try:
            project = code_projects.set_enabled(
                database, project_id, request.enabled, trace_id=new_id("trace")
            )
        except code_projects.RootRejected as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        return asdict(project)

    @router.get("/code/tasks/{task_id}/diff")
    async def code_task_diff(task_id: str) -> dict[str, Any]:
        snapshot, project = _snapshot_and_project(task_id)
        try:
            diff = vcs.working_diff(project.root)
        except vcs.GitUnavailable as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return {
            "task_id": task_id,
            "project": project.name,
            "branch": snapshot.branch,
            "base_commit": snapshot.base_commit,
            "changed_files": diff.changed_files,
            "stat": diff.stat,
            "porcelain": diff.porcelain,
        }

    @router.post("/code/tasks/{task_id}/revert")
    async def code_task_revert(task_id: str) -> dict[str, Any]:
        """Discard the task's work back to its base commit.

        Operator-invoked only, and irreversible: the harness never calls this
        (§9 forbids auto-revert). The CLI shows the diff and requires an
        explicit confirmation before reaching here.
        """
        snapshot, project = _snapshot_and_project(task_id)
        try:
            before = vcs.working_diff(project.root).changed_files
            vcs.reset_hard(project.root, snapshot.base_commit)
        except vcs.GitUnavailable as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        with transaction(database) as connection:
            events.append(
                connection,
                trace_id=new_id("trace"),
                session_id=None,
                task_id=task_id,
                event_type="code_task_reverted",
                payload={"base_commit": snapshot.base_commit, "discarded_files": before},
            )
        return {"task_id": task_id, "reverted_to": snapshot.base_commit, "discarded": before}

    def _snapshot_and_project(task_id: str):
        snapshot = code_projects.get_snapshot(database, task_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="no snapshot for this task")
        project = code_projects.get(database, snapshot.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        return snapshot, project

    return router
