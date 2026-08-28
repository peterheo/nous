"""Snapshot, diff, revert — `BUILD_SPEC_PHASE13.md` §5.1 contract 1, §6.5, §6.7.

What makes a project task's mutations reviewable. Three properties carry it:

*Snapshot before mutation.* The branch and the base commit exist before the
first `edit_file`, `write_file`, or `run_command` action is dispatched, and a
task that cannot take one **fails** rather than proceeding unsnapshotted. An
unrevertible edit is worse than a task that did not run.

*Nothing is ever reverted, merged, pushed, or deployed automatically.* A
failed task leaves its branch and its partial work standing; discarding work
the operator has not seen is worse than leaving a branch to clean up.

*A disabled project denies, and does not silently relocate.* §6.7. A task
bound to a project that is disabled mid-flight must refuse its next call — not
quietly start resolving paths against `[workspace].root`, which would put its
writes in a different tree than the one it planned against.

Real git, real SQLite: `git` is a deployment dependency of this phase (§2), so
faking it here would prove only that the fake agrees with the test.
"""

from __future__ import annotations

import subprocess

import pytest

from harness.agent.snapshot import SnapshotUnavailable, ensure_snapshot
from harness.config import AgentSettings, CodeSettings, EmbeddingSettings, Settings
from harness.store import code_projects, tasks
from harness.tools import vcs
from harness.tools.patch import apply_patch
from harness.tools.project_diff import project_diff
from harness.tools.write import write_file

BUDGETS = AgentSettings().budget_snapshot()

requires_git = pytest.mark.skipif(not vcs.available(), reason="git unavailable")

pytestmark = requires_git


@pytest.fixture
def repo(tmp_path_factory):
    """A real git work tree with one commit, so HEAD resolves."""
    root = tmp_path_factory.mktemp("repo") / "checkout"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("print('hi')\n")
    for argv in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "config", "user.email", "test@example.invalid"],
        ["git", "config", "user.name", "Test"],
        ["git", "add", "-A"],
        ["git", "commit", "-qm", "base"],
    ):
        subprocess.run(argv, cwd=root, check=True, capture_output=True)
    return root


@pytest.fixture
def project(database, repo, trace_id):
    registered = code_projects.register(
        database, name="p", root_path=str(repo), purpose="M53", trace_id=trace_id
    )
    return code_projects.set_enabled(database, registered.project_id, True, trace_id=trace_id)


def project_task(database, project, trace_id, goal="fix the bug"):
    return tasks.create(
        database,
        goal=goal,
        budgets=BUDGETS,
        project_id=project.project_id,
        trace_id=trace_id,
        enqueue=False,
    )


# ---------------------------------------------------------------------------
# §5.1 contract 1 — snapshot before mutation
# ---------------------------------------------------------------------------


def test_the_branch_and_base_commit_exist_before_the_first_mutation(
    database, project, repo, trace_id
):
    task = project_task(database, project, trace_id)
    base = vcs.head_commit(repo)

    snapshot = ensure_snapshot(database, task, trace_id=trace_id)

    assert snapshot.base_commit == base
    assert snapshot.branch == f"nous/task-{task.task_id}"
    assert vcs.current_branch(repo) == snapshot.branch
    assert code_projects.get_snapshot(database, task.task_id) is not None


def test_taking_a_snapshot_twice_reuses_the_first(database, project, trace_id):
    """Called before every mutation, so it must be idempotent — a second
    branch would orphan the first one's work."""
    task = project_task(database, project, trace_id)

    first = ensure_snapshot(database, task, trace_id=trace_id)
    second = ensure_snapshot(database, task, trace_id=trace_id)

    assert second == first


def test_a_task_that_cannot_be_snapshotted_refuses_rather_than_proceeding(
    database, project, repo, trace_id
):
    """§5.1: a task whose snapshot cannot be taken MUST fail. Proceeding
    unsnapshotted is the one outcome that makes the work unreviewable."""
    task = project_task(database, project, trace_id)
    subprocess.run(["rm", "-rf", str(repo / ".git")], check=True)

    with pytest.raises(SnapshotUnavailable):
        ensure_snapshot(database, task, trace_id=trace_id)

    assert code_projects.get_snapshot(database, task.task_id) is None


def test_a_task_without_a_project_takes_no_snapshot(database, trace_id):
    task = tasks.create(
        database, goal="ordinary", budgets=BUDGETS, trace_id=trace_id, enqueue=False
    )

    assert ensure_snapshot(database, task, trace_id=trace_id) is None
    assert code_projects.get_snapshot(database, task.task_id) is None


# ---------------------------------------------------------------------------
# §6.5 — diff, and never reverting by itself
# ---------------------------------------------------------------------------


def test_the_diff_reports_what_the_task_changed(database, project, repo, trace_id):
    task = project_task(database, project, trace_id)
    ensure_snapshot(database, task, trace_id=trace_id)
    (repo / "src" / "app.py").write_text("print('edited')\n")
    (repo / "src" / "new.py").write_text("added\n")

    report = vcs.working_diff(repo)

    assert "app.py" in report.stat
    assert "new.py" in report.porcelain
    assert report.changed_files == 2


def test_reverting_restores_the_base_commit(database, project, repo, trace_id):
    task = project_task(database, project, trace_id)
    snapshot = ensure_snapshot(database, task, trace_id=trace_id)
    (repo / "src" / "app.py").write_text("print('edited')\n")
    (repo / "src" / "new.py").write_text("added\n")

    vcs.reset_hard(repo, snapshot.base_commit)

    assert (repo / "src" / "app.py").read_text() == "print('hi')\n"
    assert not (repo / "src" / "new.py").exists()


def test_a_failed_task_keeps_its_branch_and_its_partial_work(database, project, repo, trace_id):
    """§6.5. Nothing auto-reverts: the operator reads the branch and decides."""
    task = project_task(database, project, trace_id)
    snapshot = ensure_snapshot(database, task, trace_id=trace_id)
    (repo / "src" / "app.py").write_text("half done\n")

    tasks.transition(database, task.task_id, "planning", trace_id=trace_id)
    tasks.transition(database, task.task_id, "failed", trace_id=trace_id)

    assert (repo / "src" / "app.py").read_text() == "half done\n"
    assert vcs.current_branch(repo) == snapshot.branch
    assert code_projects.get_snapshot(database, task.task_id) is not None


# ---------------------------------------------------------------------------
# §6.7 — a disabled project denies, and does not relocate
# ---------------------------------------------------------------------------


def test_a_command_interrupted_by_a_crash_is_ambiguous_and_never_re_run(
    database, project, repo, trace_id
):
    """§6.7. Unlike a write, a command has no intent hash to compare the tree
    against: it may have run fully, partly, or not at all. Say so rather than
    guess, and never re-run it — a second `git commit` is not a second copy of
    the first one."""
    from harness.agent.recover import reconcile
    from harness.tools.builtin import build_registry

    task = project_task(database, project, trace_id)
    ensure_snapshot(database, task, trace_id=trace_id)
    tasks.transition(database, task.task_id, "planning", trace_id=trace_id)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Test", "tools": ["run_command"], "completion_criteria": []}],
        trace_id=trace_id,
    )
    step = tasks.active_step(database, task.task_id)
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="run_command",
        arguments={"command": "pytest"},
        idempotency_key="idem_cmd",
        trace_id=trace_id,
    )

    reconcile(
        database,
        workspace=repo,
        registry=build_registry(write_file_max_bytes=4096),
        enqueue=False,
    )

    settled = tasks.get_action(database, action.action_id)
    assert settled.status == "failed"
    assert settled.receipt["error"] == "ambiguous_execution"
    # The branch and snapshot survive, so the operator can read what happened.
    assert code_projects.get_snapshot(database, task.task_id) is not None
    assert vcs.current_branch(repo) == f"nous/task-{task.task_id}"


def test_revert_shows_what_it_would_discard_before_it_discards_it(
    database, fake_llm, project, repo, trace_id
):
    """The one destructive subcommand in the phase. Without `--yes` it reports
    and changes nothing; §9 forbids the harness ever reverting by itself."""
    from fastapi.testclient import TestClient

    from harness.api.app import create_app
    from harness.cli import code as code_cli

    task = project_task(database, project, trace_id)
    ensure_snapshot(database, task, trace_id=trace_id)
    (repo / "src" / "app.py").write_text("half done\n")

    client = TestClient(
        create_app(
            settings=Settings(
                embeddings=EmbeddingSettings(dimension=8),
                agent=AgentSettings(enabled=True),
                code=CodeSettings(enabled=True),
            ),
            database=database,
            llm=fake_llm,
        )
    )

    preview = code_cli.execute(["revert", task.task_id], client=client)
    assert preview["would_discard"] == 1
    assert (repo / "src" / "app.py").read_text() == "half done\n", "a preview changed the tree"

    done = code_cli.execute(["revert", task.task_id, "--yes"], client=client)
    assert done["discarded"] == 1
    assert (repo / "src" / "app.py").read_text() == "print('hi')\n"


def test_project_diff_reports_the_edit_and_the_new_file(database, project, repo, trace_id):
    """§9: the receipt names no branch, root, or commit — only the diff
    content and the count of files it touches. Two more than the file's
    stated budget of 10, warranted by the two new tools this coverage adds."""
    task = project_task(database, project, trace_id)
    ensure_snapshot(database, task, trace_id=trace_id)
    (repo / "src" / "app.py").write_text("print('edited')\n")
    write_file(repo, {"path": "src/new.py", "content": "added\n"})

    result = project_diff(repo, {})

    assert result["changed_files"] == 2
    assert "app.py" in result["stat"]
    assert "new.py" in result["status"]
    assert "edited" in result["patch"]
    for forbidden in (str(repo), vcs.head_commit(repo), f"nous/task-{task.task_id}"):
        assert forbidden not in str(result)


def test_apply_patch_creates_a_snapshot_branch_and_project_diff_shows_it(
    database, project, repo, trace_id
):
    task = project_task(database, project, trace_id)
    snapshot = ensure_snapshot(database, task, trace_id=trace_id)

    apply_patch(
        repo,
        {
            "patch_text": (
                "*** Begin Patch\n"
                "*** Update File: src/app.py\n"
                "-print('hi')\n"
                "+print('bye')\n"
                "*** End Patch"
            )
        },
    )

    assert vcs.current_branch(repo) == snapshot.branch
    assert (repo / "src" / "app.py").read_text() == "print('bye')\n"
    result = project_diff(repo, {})
    assert "bye" in result["patch"]


async def test_disabling_a_project_denies_its_task_rather_than_relocating_it(
    database, fake_llm, project, repo, trace_id
):
    """The M50 implementation silently fell back to `[workspace].root`, which
    would put a task's writes in a different tree than the one it planned
    against. §6.7 says deny."""
    from harness.api.app import create_app

    app = create_app(
        settings=Settings(
            embeddings=EmbeddingSettings(dimension=8),
            agent=AgentSettings(enabled=True),
            code=CodeSettings(enabled=True),
        ),
        database=database,
        llm=fake_llm,
    )
    gateway = app.state.services.gateway
    task = project_task(database, project, trace_id)
    assert gateway.path_policy(task.task_id).root == repo.resolve()

    code_projects.set_enabled(database, project.project_id, False, trace_id=trace_id)

    result = await gateway.execute(
        "read_file",
        {"path": "src/app.py"},
        allowed_tools={"read_file"},
        trace_id=trace_id,
        session_id=None,
        task_id=task.task_id,
    )
    assert result.ok is False
    assert result.error == "project_disabled"
