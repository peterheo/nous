"""Snapshot before mutation — `BUILD_SPEC_PHASE13.md` §5.1 contract 1, §6.5.

A project task's edits have to be reviewable and revertible, and the only
moment that can be guaranteed is *before the first one lands*. So the branch
and the base commit exist before the first `edit_file`, `write_file`, or
`run_command` action is dispatched, and a task that cannot take a snapshot
fails rather than proceeding — an unrevertible edit is worse than a task that
did not run.

Idempotent, because it is called before every mutation rather than once: a
second branch would orphan the first one's work, and a task resuming after a
restart must land back on its own.

Nothing here reverts, merges, pushes, commits, or deploys. Those are §9 stop
lines, and `harness/tools/vcs.py` has no function for any of them.
"""

from __future__ import annotations

from harness.store import code_projects, tasks
from harness.store.db import Database
from harness.tools import vcs

# Every tool that can change a project tree. `run_command` joins the file tools
# here and nowhere else: a command is the one mutation whose extent the harness
# cannot predict, which is precisely why it must not run unsnapshotted.
#
# `apply_patch` is deliberately NOT a member of this set either — it is still
# a `PROJECT_ONLY_TOOLS` member and still requires a project with a snapshot
# branch before dispatch, so the branch remains its rollback path. It is
# excluded here for the same reason `harness/tools/code.py:MUTATING_FILE_TOOLS`
# excludes it: sites keyed off this set assume a single `arguments["path"]`,
# which `apply_patch` (`patch_text` carries several paths) does not have.
# Multi-file prior-state tracking for `apply_patch` is a future enhancement.
MUTATING_PROJECT_TOOLS: frozenset[str] = frozenset(
    {"write_file", "edit_file", "run_command"}
)


class SnapshotUnavailable(RuntimeError):  # noqa: N818 - domain term from §5.1
    """No branch or base commit could be recorded, so no mutation may run."""


def ensure_snapshot(
    database: Database, task: tasks.Task, *, trace_id: str
) -> code_projects.Snapshot | None:
    """Return this task's snapshot, taking it if it does not exist yet.

    ``None`` for a task with no project: those resolve against
    `[workspace].root`, which predates Phase 13 and is not branch-managed.
    """
    if task.project_id is None:
        return None
    existing = code_projects.get_snapshot(database, task.task_id)
    if existing is not None:
        return existing

    project = code_projects.get(database, task.project_id)
    if project is None or not project.enabled:
        raise SnapshotUnavailable("project_unavailable")
    try:
        base_commit = vcs.head_commit(project.root)
        branch = f"nous/task-{task.task_id}"
        vcs.create_branch(project.root, branch)
    except vcs.GitUnavailable as error:
        raise SnapshotUnavailable(str(error)) from error

    return code_projects.record_snapshot(
        database,
        task_id=task.task_id,
        project_id=project.project_id,
        base_commit=base_commit,
        branch=branch,
        trace_id=trace_id,
    )
