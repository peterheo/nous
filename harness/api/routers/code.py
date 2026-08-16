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
from harness.store import code_projects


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

    return router
