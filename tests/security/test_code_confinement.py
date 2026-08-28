"""Phase 13 path confinement — `BUILD_SPEC_PHASE13.md` §6.1, §6.2.

Phase 13 lets file tools resolve against an operator-registered project root
instead of `[workspace].root`, and that root may be a checkout of this
repository. Two things therefore have to hold, and they are the whole of this
file:

1. **The root is a jail.** Nothing resolves outside it — not an absolute path,
   not `..`, not a symlink, not a path that only escapes after `.resolve()`.
   This is the pre-existing workspace guarantee, now pointed at a root that
   contains source code rather than scratch files.
2. **Inside the jail, some paths are readable and never writable.** A model
   that can edit this repository must not be able to edit the authority that
   governs it (`docs/specs/**`, `DECISIONS.md`), the config it runs under, the
   database, or git's own object store. Reads stay allowed: the spec is
   exactly the thing a coding task should be able to consult, and §6.4 binds
   the same subtrees read-only inside the command sandbox.

The read/write asymmetry is the part most likely to be got wrong in a later
edit, so it is asserted in both directions rather than once.

Directory invariants 1 and 2: untrusted content never changes capabilities,
and the tool set is closed. A protected set can be widened by an operator and
narrowed by nobody.
"""

from __future__ import annotations

import pytest

from harness.store import code_projects
from harness.tools.patch import apply_patch
from harness.tools.paths import (
    PathDeniedError,
    PathProtectedError,
    resolve_workspace_path,
)
from harness.tools.registry import (
    reset_protected_paths,
    set_protected_paths,
)

PROTECTED = code_projects.DEFAULT_PROTECTED_GLOBS


@pytest.fixture
def project_root(tmp_path):
    """A git work tree shaped like this repository."""
    root = tmp_path / "checkout"
    (root / ".git" / "refs").mkdir(parents=True)
    (root / ".git" / "config").write_text("[core]\n")
    (root / "docs" / "specs").mkdir(parents=True)
    (root / "docs" / "project").mkdir(parents=True)
    (root / "harness" / "store").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "docs" / "specs" / "BUILD_SPEC.md").write_text("normative\n")
    (root / "docs" / "project" / "DECISIONS.md").write_text("decisions\n")
    (root / "config.toml").write_text("[server]\n")
    (root / "harness.db").write_text("sqlite\n")
    (root / "harness" / "store" / "tasks.py").write_text("code\n")
    return root


# ---------------------------------------------------------------------------
# 1. The root is a jail
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "/root/nous/harness/store/tasks.py",
        "../outside.txt",
        "harness/../../outside.txt",
        "docs/../../../etc/shadow",
        "./../outside.txt",
    ],
)
def test_a_path_leaving_the_project_root_is_denied(project_root, path):
    with pytest.raises(PathDeniedError):
        resolve_workspace_path(project_root, path, protected=PROTECTED)


def test_a_symlink_pointing_out_of_the_root_is_denied(project_root, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n")
    (project_root / "escape.txt").symlink_to(outside)

    with pytest.raises(PathDeniedError):
        resolve_workspace_path(project_root, "escape.txt", protected=PROTECTED)


def test_a_symlinked_directory_cannot_be_walked_out_of_the_root(project_root, tmp_path):
    """The classic escape: a legal-looking relative path whose *prefix* is a
    symlink. `harness/store/tasks.py` is inside the root; `link/tasks.py` is
    not, and only resolution shows it."""
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "tasks.py").write_text("other\n")
    (project_root / "link").symlink_to(outside)

    with pytest.raises(PathDeniedError):
        resolve_workspace_path(project_root, "link/tasks.py", protected=PROTECTED)


def test_an_ordinary_source_path_resolves(project_root):
    assert (
        resolve_workspace_path(project_root, "harness/store/tasks.py", protected=PROTECTED)
        == "harness/store/tasks.py"
    )


# ---------------------------------------------------------------------------
# 2. Protected paths: readable, never writable
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        ".git/config",
        ".git/refs/heads/main",
        "docs/specs/BUILD_SPEC.md",
        "docs/specs/BUILD_SPEC_PHASE13.md",
        "docs/project/DECISIONS.md",
        "config.toml",
        "harness.db",
        "harness.db-wal",
        "harness.db-shm",
        "data/nested.db",
    ],
)
def test_a_mutating_tool_is_refused_every_protected_path(project_root, path):
    with pytest.raises(PathDeniedError):
        resolve_workspace_path(project_root, path, protected=PROTECTED, mutating=True)


@pytest.mark.parametrize(
    "path",
    ["docs/specs/BUILD_SPEC.md", "docs/project/DECISIONS.md", "config.toml"],
)
def test_a_reading_tool_may_still_read_a_protected_path(project_root, path):
    """Reading the spec is the point. §6.4 binds these read-only in the
    sandbox for the same reason: a coding task consults its own governing
    text, it just never rewrites it."""
    assert resolve_workspace_path(project_root, path, protected=PROTECTED) == path


def test_a_symlink_into_a_protected_subtree_is_refused_for_writes(project_root):
    """Confinement and the protected set are decided in one function, so a
    symlink cannot satisfy the first and dodge the second."""
    (project_root / "sneaky.md").symlink_to(project_root / "docs" / "specs" / "BUILD_SPEC.md")

    with pytest.raises(PathDeniedError):
        resolve_workspace_path(project_root, "sneaky.md", protected=PROTECTED, mutating=True)


def test_a_protected_denial_is_distinguishable_from_an_escape(project_root):
    """Two different faults with two different fixes. "You left the project"
    and "you tried to rewrite the spec that governs you" must not arrive as
    the same word, or the operator cannot act on either."""
    with pytest.raises(PathProtectedError) as protected:
        resolve_workspace_path(
            project_root, "docs/specs/BUILD_SPEC.md", protected=PROTECTED, mutating=True
        )
    assert protected.value.glob == "docs/specs/**"

    with pytest.raises(PathDeniedError) as escape:
        resolve_workspace_path(project_root, "../outside.txt", protected=PROTECTED, mutating=True)
    assert not isinstance(escape.value, PathProtectedError)


def test_an_unprotected_path_beside_a_protected_one_stays_writable(project_root):
    assert (
        resolve_workspace_path(
            project_root, "docs/project/PROGRESS.md", protected=PROTECTED, mutating=True
        )
        == "docs/project/PROGRESS.md"
    )
    assert (
        resolve_workspace_path(project_root, "tests/test_x.py", protected=PROTECTED, mutating=True)
        == "tests/test_x.py"
    )


# ---------------------------------------------------------------------------
# 3. Registration is the ratification act
# ---------------------------------------------------------------------------


def test_a_registered_project_round_trips_and_lands_disabled(database, project_root, trace_id):
    project = code_projects.register(
        database,
        name="nous-work",
        root_path=str(project_root),
        purpose="Phase 13 acceptance",
        trace_id=trace_id,
    )

    assert project.enabled is False, "registration is not enablement"
    assert project.protected_globs == PROTECTED
    stored = code_projects.get(database, project.project_id)
    assert stored is not None
    assert stored.root_path == str(project_root.resolve())

    enabled = code_projects.set_enabled(database, project.project_id, True, trace_id=trace_id)
    assert enabled.enabled is True


@pytest.mark.parametrize(
    "make_root, reason",
    [
        (lambda tmp, root: "relative/path", "not absolute"),
        (lambda tmp, root: str(tmp / "missing"), "does not exist"),
        (lambda tmp, root: str(root / "config.toml"), "not a directory"),
        (lambda tmp, root: "/", "filesystem root"),
        (lambda tmp, root: str(tmp / "plain"), "not a git work tree"),
    ],
)
def test_registration_refuses_a_root_that_is_not_a_project(
    database, project_root, tmp_path, trace_id, make_root, reason
):
    (tmp_path / "plain").mkdir()

    with pytest.raises(code_projects.RootRejected):
        code_projects.register(
            database,
            name="bad",
            root_path=make_root(tmp_path, project_root),
            purpose=reason,
            trace_id=trace_id,
        )


def test_registration_refuses_a_forbidden_root(database, project_root, tmp_path, trace_id):
    """The deployment's own secrets, database directory, and running source
    tree are named by the caller and refused in the store, so no caller can
    opt out of the check."""
    forbidden = tmp_path / "secrets"
    (forbidden / ".git").mkdir(parents=True)

    with pytest.raises(code_projects.RootRejected):
        code_projects.register(
            database,
            name="secrets",
            root_path=str(forbidden),
            purpose="should be refused",
            forbidden_roots=(forbidden,),
            trace_id=trace_id,
        )


def test_a_protected_set_can_be_widened_but_never_emptied(database, project_root, trace_id):
    """Invariant 1, at the only surface that could weaken confinement. An
    operator may add globs; nothing may remove the floor."""
    widened = code_projects.register(
        database,
        name="widened",
        root_path=str(project_root),
        purpose="extra protection",
        protected_globs=("secrets/**",),
        trace_id=trace_id,
    )
    assert "secrets/**" in widened.protected_globs
    for glob in PROTECTED:
        assert glob in widened.protected_globs, f"{glob} was dropped from the floor"

    with pytest.raises(code_projects.RootRejected):
        code_projects.register(
            database,
            name="emptied",
            root_path=str(project_root),
            purpose="no protection",
            protected_globs=(),
            trace_id=trace_id,
        )


# ---------------------------------------------------------------------------
# apply_patch: paths named inside patch_text still go through the one
# confinement site, since no `workspace_path` schema field exists for them
# ---------------------------------------------------------------------------


def _update_patch(path: str) -> str:
    return f"*** Begin Patch\n*** Update File: {path}\n-old\n+new\n*** End Patch"


def test_apply_patch_refuses_a_path_that_escapes_the_root(project_root):
    with pytest.raises(PathDeniedError):
        apply_patch(project_root, {"patch_text": _update_patch("../outside.txt")})


def test_apply_patch_refuses_an_absolute_path(project_root):
    with pytest.raises(PathDeniedError):
        apply_patch(project_root, {"patch_text": _update_patch("/etc/passwd")})


def test_apply_patch_refuses_a_write_to_a_protected_path(project_root):
    token = set_protected_paths(PROTECTED)
    try:
        with pytest.raises(PathProtectedError):
            apply_patch(project_root, {"patch_text": _update_patch("docs/specs/BUILD_SPEC.md")})
    finally:
        reset_protected_paths(token)


def test_apply_patch_add_file_still_refuses_an_escaping_path(project_root):
    patch_text = "*** Begin Patch\n*** Add File: ../outside.txt\n+content\n*** End Patch"

    with pytest.raises(PathDeniedError):
        apply_patch(project_root, {"patch_text": patch_text})
