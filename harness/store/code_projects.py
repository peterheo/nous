"""Operator-registered project roots — the ratification act of Phase 13.

A row here is what authorizes a task to mutate files inside a directory, and
it is written only by an operator through `/code/projects` (§6.1). The model
can call tools inside a registered root; it can never see, name, create,
enable, or reconfigure one, and it never chooses its own root. That is the
whole of "model proposes, infrastructure decides" for this phase.

Three properties are worth stating once rather than at each call site.

*Registration is not enablement.* A row lands `enabled = 0`. Enabling is a
second, explicit operator act, so a mistyped path is inert rather than live.

*The root is validated here, not at the caller.* Absolute, existing, a
directory, a git work tree, not the filesystem root, and not one of the
deployment paths the caller names as forbidden. Putting this in the store is
the same trade `record_correction` makes: no writer can opt out of it.

*The protected floor cannot be lowered.* `DEFAULT_PROTECTED_GLOBS` is a
minimum, not a default. An operator may widen it at registration; a narrower
list is silently unioned back up to the floor, and an empty one is refused.
Confinement that can be switched off by supplying `[]` is not confinement, and
the surface that would do it is the only one that could.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from harness.ids import new_id, utc_now
from harness.serialization import canonical_json
from harness.store import events
from harness.store.db import Database, transaction

# The floor. Writable-never, readable-always (§6.2): the model may consult the
# text that governs it and may not rewrite it. `.git` keeps history honest,
# `config.toml` and the database are Phase 12 §9's prohibition kept verbatim,
# and the two spec paths are "no authority from model text" made mechanical.
DEFAULT_PROTECTED_GLOBS: tuple[str, ...] = (
    ".git/**",
    "docs/specs/**",
    "docs/project/DECISIONS.md",
    "config.toml",
    "**/*.db",
    "**/*.db-wal",
    "**/*.db-shm",
)


class RootRejected(ValueError):  # noqa: N818
    """A proposed project root, or its protected set, is not admissible.

    Named for the domain rather than the suffix, matching `IllegalTransition`
    and `VersionConflict` in `store/tasks.py`. Its message is a closed reason
    (`root_not_a_git_work_tree`, `root_forbidden`, …), never free text: the
    operator surface returns it verbatim, and a refusal the caller cannot act
    on buys nothing.
    """


@dataclass(frozen=True, slots=True)
class Project:
    project_id: str
    name: str
    root_path: str
    purpose: str
    protected_globs: tuple[str, ...]
    enabled: bool
    created_at: str
    disabled_at: str | None

    @property
    def root(self) -> Path:
        return Path(self.root_path)


def _project(row: sqlite3.Row) -> Project:
    return Project(
        project_id=row["project_id"],
        name=row["name"],
        root_path=row["root_path"],
        purpose=row["purpose"],
        protected_globs=tuple(json.loads(row["protected_globs"])),
        enabled=bool(row["enabled"]),
        created_at=row["created_at"],
        disabled_at=row["disabled_at"],
    )


def _validated_root(root_path: str, forbidden_roots: tuple[Path, ...]) -> Path:
    candidate = Path(root_path)
    if not candidate.is_absolute():
        raise RootRejected("root_not_absolute")
    resolved = candidate.expanduser().resolve()
    if resolved == Path(resolved.anchor):
        raise RootRejected("root_is_filesystem_root")
    if not resolved.exists():
        raise RootRejected("root_not_found")
    if not resolved.is_dir():
        raise RootRejected("root_not_a_directory")
    # A work tree, so §6.5 can snapshot and the operator can review a diff.
    # `.git` is a directory in a clone and a file in a linked worktree.
    if not (resolved / ".git").exists():
        raise RootRejected("root_not_a_git_work_tree")
    for forbidden in forbidden_roots:
        limit = forbidden.expanduser().resolve()
        if resolved == limit or resolved.is_relative_to(limit) or limit.is_relative_to(resolved):
            raise RootRejected("root_forbidden")
    return resolved


def _validated_globs(protected_globs: tuple[str, ...] | None) -> tuple[str, ...]:
    if protected_globs is None:
        return DEFAULT_PROTECTED_GLOBS
    if not protected_globs:
        raise RootRejected("protected_set_empty")
    # Union, never replacement: a caller may add to the floor and may not
    # stand below it.
    extra = tuple(glob for glob in protected_globs if glob not in DEFAULT_PROTECTED_GLOBS)
    return DEFAULT_PROTECTED_GLOBS + extra


def register(
    database: Database,
    *,
    name: str,
    root_path: str,
    purpose: str,
    protected_globs: tuple[str, ...] | None = None,
    forbidden_roots: tuple[Path, ...] = (),
    trace_id: str,
) -> Project:
    """Register a project root, disabled. The operator's ratification act."""
    resolved = _validated_root(root_path, forbidden_roots)
    globs = _validated_globs(protected_globs)
    project_id = new_id("project")
    now = utc_now()
    with transaction(database) as connection:
        try:
            connection.execute(
                "INSERT INTO code_projects("
                "project_id, name, root_path, purpose, protected_globs, enabled, created_at"
                ") VALUES (?, ?, ?, ?, ?, 0, ?)",
                (project_id, name, str(resolved), purpose, canonical_json(list(globs)), now),
            )
        except sqlite3.IntegrityError as error:
            raise RootRejected("project_already_registered") from error
        events.append(
            connection,
            trace_id=trace_id,
            session_id=None,
            task_id=None,
            event_type="code_project_registered",
            payload={"project_id": project_id, "name": name, "root_path": str(resolved)},
        )
        row = connection.execute(
            "SELECT * FROM code_projects WHERE project_id = ?", (project_id,)
        ).fetchone()
    return _project(row)


def get(database: Database, project_id: str) -> Project | None:
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM code_projects WHERE project_id = ?", (project_id,)
        ).fetchone()
    return _project(row) if row is not None else None


def get_by_name(database: Database, name: str) -> Project | None:
    with transaction(database) as connection:
        row = connection.execute("SELECT * FROM code_projects WHERE name = ?", (name,)).fetchone()
    return _project(row) if row is not None else None


def list_projects(database: Database) -> list[Project]:
    with transaction(database) as connection:
        rows = connection.execute("SELECT * FROM code_projects ORDER BY created_at").fetchall()
    return [_project(row) for row in rows]


def set_enabled(database: Database, project_id: str, enabled: bool, *, trace_id: str) -> Project:
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM code_projects WHERE project_id = ?", (project_id,)
        ).fetchone()
        if row is None:
            raise RootRejected("project_not_found")
        connection.execute(
            "UPDATE code_projects SET enabled = ?, disabled_at = ? WHERE project_id = ?",
            (1 if enabled else 0, None if enabled else now, project_id),
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=None,
            task_id=None,
            event_type="code_project_enabled" if enabled else "code_project_disabled",
            payload={"project_id": project_id, "name": row["name"]},
        )
        updated = connection.execute(
            "SELECT * FROM code_projects WHERE project_id = ?", (project_id,)
        ).fetchone()
    return _project(updated)


@dataclass(frozen=True, slots=True)
class Snapshot:
    task_id: str
    project_id: str
    base_commit: str
    branch: str
    created_at: str


def _snapshot(row: sqlite3.Row) -> Snapshot:
    return Snapshot(
        task_id=row["task_id"],
        project_id=row["project_id"],
        base_commit=row["base_commit"],
        branch=row["branch"],
        created_at=row["created_at"],
    )


def record_snapshot(
    database: Database,
    *,
    task_id: str,
    project_id: str,
    base_commit: str,
    branch: str,
    trace_id: str,
) -> Snapshot:
    """Record the point a task's work will be measured and reverted against.

    Written before the first mutation (§5.1 contract 1) and never updated: the
    base commit is what `revert` restores, so moving it would silently redefine
    what "revert" means half way through a task.
    """
    now = utc_now()
    with transaction(database) as connection:
        connection.execute(
            "INSERT OR IGNORE INTO code_task_snapshots("
            "task_id, project_id, base_commit, branch, created_at) VALUES (?, ?, ?, ?, ?)",
            (task_id, project_id, base_commit, branch, now),
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=None,
            task_id=task_id,
            event_type="code_snapshot_taken",
            payload={"project_id": project_id, "branch": branch, "base_commit": base_commit},
        )
        row = connection.execute(
            "SELECT * FROM code_task_snapshots WHERE task_id = ?", (task_id,)
        ).fetchone()
    return _snapshot(row)


def get_snapshot(database: Database, task_id: str) -> Snapshot | None:
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM code_task_snapshots WHERE task_id = ?", (task_id,)
        ).fetchone()
    return _snapshot(row) if row is not None else None


def is_bound_to_disabled_project(database: Database, task_id: str | None) -> bool:
    """Whether this task names a project that is no longer enabled.

    The distinction `enabled_for_task` cannot make on its own, and §6.7 turns
    on it: a task with *no* project resolves against `[workspace].root`, while
    a task whose project was disabled mid-flight must be **denied**. Treating
    the second as the first would silently relocate its writes into a different
    tree than the one it planned against.
    """
    if task_id is None:
        return False
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT p.enabled FROM tasks t "
            "JOIN code_projects p ON p.project_id = t.project_id "
            "WHERE t.task_id = ?",
            (task_id,),
        ).fetchone()
    return row is not None and not bool(row["enabled"])


def enabled_for_task(database: Database, task_id: str | None) -> Project | None:
    """The enabled project a task resolves against, or None.

    The single source of the root a tool call is confined to (§6.2). It reads
    durable task state the model never writes, and returns None for a
    disabled project so that disabling one takes effect on the next call
    rather than needing the task to be torn down.
    """
    if task_id is None:
        return None
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT p.* FROM code_projects p "
            "JOIN tasks t ON t.project_id = p.project_id "
            "WHERE t.task_id = ? AND p.enabled = 1",
            (task_id,),
        ).fetchone()
    return _project(row) if row is not None else None
