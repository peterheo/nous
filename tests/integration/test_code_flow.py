"""The Phase 13 operator surface, end to end — `BUILD_SPEC_PHASE13.md` §6.1.

Real ASGI, real SQLite. What this proves that `tests/security/` does not: the
routes exist, the master switch actually gates them, registration reaches the
store, and a task bound to an enabled project resolves its file tools against
that project's root rather than `[workspace].root`.

The confinement *rules* live in `tests/security/test_code_confinement.py`.
This file only asserts that the surface reaches them — the same split the
ingestion wiring set uses.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.agent import plan
from harness.agent.execution import prepare_write, record_edit_match_shadow
from harness.api.app import create_app
from harness.config import (
    AgentSettings,
    CodeSettings,
    EmbeddingSettings,
    Settings,
    WorkspaceSettings,
)
from harness.store import code_projects, events, tasks
from harness.tools.gateway import ProjectDisabledError
from harness.tools.registry import ToolInputError


def _settings(enabled=True, workspace_root=None):
    kwargs = {}
    if workspace_root is not None:
        kwargs["workspace"] = WorkspaceSettings(root=workspace_root)
    return Settings(
        embeddings=EmbeddingSettings(dimension=8),
        agent=AgentSettings(enabled=True),
        code=CodeSettings(enabled=enabled),
        **kwargs,
    )


def client_for(database, fake_llm, *, enabled=True):
    return TestClient(create_app(settings=_settings(enabled), database=database, llm=fake_llm))


def _services(database, fake_llm, *, enabled=True, workspace_root=None):
    app = create_app(settings=_settings(enabled, workspace_root), database=database, llm=fake_llm)
    return app.state.services


def _enabled_project(database, work_tree, trace_id, *, name="nous-work"):
    project = code_projects.register(
        database,
        name=name,
        root_path=str(work_tree),
        purpose="Phase 13",
        trace_id=trace_id,
    )
    return code_projects.set_enabled(database, project.project_id, True, trace_id=trace_id)


@pytest.fixture
def work_tree(tmp_path_factory):
    # Deliberately not under `tmp_path`: the `database` fixture puts the
    # SQLite file there, and a project root inside the database directory is
    # refused by design (§6.1). Sharing the directory would test the fixture
    # layout rather than the surface.
    root = tmp_path_factory.mktemp("work") / "checkout"
    (root / ".git").mkdir(parents=True)
    (root / "docs" / "specs").mkdir(parents=True)
    (root / "docs" / "specs" / "BUILD_SPEC.md").write_text("normative\n")
    (root / "app.py").write_text("print('hi')\n")
    return root


def test_the_master_switch_gates_the_whole_surface(database, fake_llm, work_tree):
    """`[code].enabled = false` is the shipped posture, so this is what the
    deployment does today: the routes exist and refuse."""
    client = client_for(database, fake_llm, enabled=False)

    assert client.get("/code/projects").status_code == 409
    response = client.post(
        "/code/projects",
        json={"name": "x", "root_path": str(work_tree), "purpose": "p"},
    )
    assert response.status_code == 409


def test_registering_then_enabling_is_two_operator_acts(database, fake_llm, work_tree):
    client = client_for(database, fake_llm)

    created = client.post(
        "/code/projects",
        json={"name": "nous-work", "root_path": str(work_tree), "purpose": "Phase 13"},
    )
    assert created.status_code == 200
    project = created.json()
    assert project["enabled"] is False, "registration is not enablement"

    assert [row["name"] for row in client.get("/code/projects").json()] == ["nous-work"]

    enabled = client.post(f"/code/projects/{project['project_id']}/enable", json={"enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True


def test_a_refused_root_names_the_rule_that_refused_it(database, fake_llm, tmp_path):
    """A refusal the operator cannot act on buys nothing — the same reason
    `TOOL_INPUT_REASONS` is a closed vocabulary rather than a message."""
    client = client_for(database, fake_llm)
    (tmp_path / "not-a-repo").mkdir()

    response = client.post(
        "/code/projects",
        json={"name": "bad", "root_path": str(tmp_path / "not-a-repo"), "purpose": "p"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "root_not_a_git_work_tree"


def test_a_task_bound_to_a_project_resolves_against_that_root(
    database, fake_llm, work_tree, trace_id, tmp_path
):
    """The whole point of the phase: durable operator-set state, not a word
    match on the goal, decides which root a task's file tools see."""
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

    project = code_projects.register(
        database,
        name="nous-work",
        root_path=str(work_tree),
        purpose="Phase 13",
        trace_id=trace_id,
    )
    code_projects.set_enabled(database, project.project_id, True, trace_id=trace_id)

    budgets = AgentSettings().budget_snapshot()
    bound = tasks.create(
        database,
        goal="fix the failing test",
        budgets=budgets,
        project_id=project.project_id,
        trace_id=trace_id,
        enqueue=False,
    )
    unbound = tasks.create(
        database, goal="ordinary task", budgets=budgets, trace_id=trace_id, enqueue=False
    )

    assert gateway.path_policy(bound.task_id).root == work_tree.resolve()
    assert gateway.path_policy(unbound.task_id).root == gateway.workspace
    assert gateway.path_policy(None).root == gateway.workspace

    # And the protected floor travels with the project, not with the workspace.
    assert ".git/**" in gateway.path_policy(bound.task_id).protected
    assert gateway.path_policy(unbound.task_id).protected == ()


def test_disabling_a_project_denies_its_tasks_rather_than_relocating_them(
    database, fake_llm, work_tree, trace_id
):
    """Disabling takes effect on the next call rather than needing the task
    torn down, so an operator can stop a running task reaching a tree without
    cancelling it — and the stop is a *denial*.

    Corrected 2026-08-16. M50 shipped the fallback this test originally
    asserted: a disabled project dropped its tasks back to `[workspace].root`,
    which relocates a task's writes into a different tree than the one it
    planned against and reads to the operator as "disabling did nothing".
    §6.7 says deny.
    """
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

    project = code_projects.register(
        database,
        name="nous-work",
        root_path=str(work_tree),
        purpose="Phase 13",
        trace_id=trace_id,
    )
    code_projects.set_enabled(database, project.project_id, True, trace_id=trace_id)
    task = tasks.create(
        database,
        goal="edit something",
        budgets=AgentSettings().budget_snapshot(),
        project_id=project.project_id,
        trace_id=trace_id,
        enqueue=False,
    )
    assert gateway.path_policy(task.task_id).root == work_tree.resolve()

    code_projects.set_enabled(database, project.project_id, False, trace_id=trace_id)

    with pytest.raises(ProjectDisabledError):
        gateway.path_policy(task.task_id)
    # A task that never had a project is untouched by any of this.
    assert gateway.path_policy(None).root == gateway.workspace


async def test_a_write_to_a_protected_path_is_denied_and_names_the_rule(
    database, fake_llm, work_tree, trace_id
):
    """The whole confinement chain through a real gateway call: project root
    selected from durable task state, protected set applied to a mutating
    tool, denial audited as `path_protected` with the glob that fired.

    `read_file` on the same path succeeds in the same test, because the
    read/write asymmetry is the part a later edit is most likely to collapse.
    """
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

    project = code_projects.register(
        database,
        name="nous-work",
        root_path=str(work_tree),
        purpose="Phase 13",
        trace_id=trace_id,
    )
    code_projects.set_enabled(database, project.project_id, True, trace_id=trace_id)
    task = tasks.create(
        database,
        goal="rewrite the spec",
        budgets=AgentSettings().budget_snapshot(),
        project_id=project.project_id,
        trace_id=trace_id,
        enqueue=False,
    )

    denied = await gateway.execute(
        "write_file",
        {"path": "docs/specs/BUILD_SPEC.md", "content": "amended by me"},
        allowed_tools={"write_file"},
        trace_id=trace_id,
        session_id=None,
        task_id=task.task_id,
    )
    assert denied.ok is False
    assert denied.error == "path_protected"
    assert (work_tree / "docs" / "specs" / "BUILD_SPEC.md").read_text() == "normative\n"

    denials = [
        event
        for event in events.list_events(database)
        if event.type == "tool_denied" and event.payload.get("reason") == "path_protected"
    ]
    assert len(denials) == 1
    assert denials[0].payload["protected_glob"] == "docs/specs/**"

    # ...and the same path is readable, which is why it is in the tree.
    read = await gateway.execute(
        "read_file",
        {"path": "docs/specs/BUILD_SPEC.md"},
        allowed_tools={"read_file"},
        trace_id=trace_id,
        session_id=None,
        task_id=task.task_id,
    )
    assert read.ok is True, "a protected path must stay readable"


def test_registration_clears_the_per_edit_park_and_only_that(
    database, fake_llm, work_tree, trace_id
):
    """§6.3. Every overwrite parks without a project, which is unusable for
    coding — a 15-edit task would need the operator 15 times. Registration is
    the operator's standing answer for that root, and it clears exactly that
    one thing: same root, same protected set, no external authority.
    """
    workspace = work_tree.parent / "workspace"
    workspace.mkdir()
    (workspace / "app.py").write_text("print('workspace')\n")

    services = _services(database, fake_llm, workspace_root=workspace)
    gateway = services.gateway
    project = _enabled_project(database, work_tree, trace_id)
    budgets = AgentSettings().budget_snapshot()

    bound = tasks.create(
        database,
        goal="fix the bug",
        budgets=budgets,
        project_id=project.project_id,
        trace_id=trace_id,
        enqueue=False,
    )
    unbound = tasks.create(
        database, goal="write a file", budgets=budgets, trace_id=trace_id, enqueue=False
    )

    arguments = {"path": "app.py", "content": "print('replaced')\n"}
    _, _, bound_parks = prepare_write(database, gateway, bound, arguments)
    assert bound_parks is False, "a registered project must not park on every edit"

    # Same relative path, resolved against [workspace].root, where it also
    # exists -- so the only difference between the two cases is the project.
    _, _, unbound_parks = prepare_write(database, gateway, unbound, arguments)
    assert unbound_parks is True, "an unregistered overwrite still needs the operator"

    # Cleared the park, granted nothing else: the root and the floor are
    # untouched, so a protected path is still refused.
    assert gateway.path_policy(bound.task_id).root == work_tree.resolve()
    assert "docs/specs/**" in gateway.path_policy(bound.task_id).protected


def test_an_edit_intent_hash_is_the_post_edit_content(database, fake_llm, work_tree, trace_id):
    """`intent_hash` is what crash recovery compares against the file, so for
    an edit it must be the bytes the file ends up with — not the arguments."""
    services = _services(database, fake_llm)
    project = _enabled_project(database, work_tree, trace_id)
    task = tasks.create(
        database,
        goal="rename the greeting",
        budgets=AgentSettings().budget_snapshot(),
        project_id=project.project_id,
        trace_id=trace_id,
        enqueue=False,
    )

    intent_hash, prior, parks = prepare_write(
        database,
        services.gateway,
        task,
        {"path": "app.py", "old_text": "hi", "new_text": "hello"},
        "edit_file",
    )

    expected = (work_tree / "app.py").read_text().replace("hi", "hello")
    assert intent_hash == tasks.content_hash(expected.encode("utf-8"))
    assert prior["content"] == "print('hi')\n", "prior state is what revert restores"
    assert parks is False


def test_the_new_tools_are_offered_only_to_a_project_task(database, fake_llm, work_tree, trace_id):
    """§6.6. Durable operator-set state decides, not a reading of the goal."""
    registry = _services(database, fake_llm).registry
    assert registry.get("edit_file") is not None, "[code].enabled should register the tool"

    without = plan.allowed_tool_ids(registry, "edit app.py to fix the bug", project_id=None)
    assert "edit_file" not in without
    assert "run_command" not in without

    project = _enabled_project(database, work_tree, trace_id)
    with_project = plan.allowed_tool_ids(registry, "fix the bug", project_id=project.project_id)
    assert "edit_file" in with_project
    assert "write_file" in with_project, "a project task may create new files too"


def test_the_master_switch_keeps_edit_file_out_of_the_registry(database, fake_llm):
    """Off means absent, not merely unoffered: a plan naming the tool cannot
    reach it however it is written."""
    registry = _services(database, fake_llm, enabled=False).registry
    assert registry.get("edit_file") is None
    assert "edit_file" not in registry.tool_ids()


def test_a_failed_edit_records_what_a_relaxed_matcher_would_have_done(
    database, fake_llm, work_tree, trace_id
):
    """The measurement `edit_file` stays exact-match *for* (DECISIONS.md
    2026-08-16). A miss writes the tier that would have rescued it, so the
    question "does forgiving layout actually help, on our model" is answered
    from `events` rather than from another harness's design.
    """
    services = _services(database, fake_llm)
    project = _enabled_project(database, work_tree, trace_id)
    task = tasks.create(
        database,
        goal="fix the greeting",
        budgets=AgentSettings().budget_snapshot(),
        project_id=project.project_id,
        trace_id=trace_id,
        enqueue=False,
    )
    (work_tree / "nested.py").write_text("def f():\n    if x:\n        return 1\n")

    # Correct tokens, flattened indentation — the commonest edit failure.
    with pytest.raises(ToolInputError):
        prepare_write(
            database,
            services.gateway,
            task,
            {
                "path": "nested.py",
                "old_text": "if x:\n    return 1",
                "new_text": "if y:\n    return 2",
            },
            "edit_file",
        )
    record_edit_match_shadow(
        database,
        task=task,
        arguments={"path": "nested.py", "old_text": "if x:\n    return 1"},
        gateway=services.gateway,
        reason="edit_no_match",
        trace_id=trace_id,
    )

    shadow = [e for e in events.list_events(database) if e.type == "edit_match_shadow"]
    assert len(shadow) == 1
    assert shadow[0].payload["exact"] == 0
    assert shadow[0].payload["rescued_by"] == "indentation_flexible"
    # Derived facts only: the quoted text never reaches a durable payload.
    assert "return 1" not in repr(shadow[0].payload)


def test_a_task_cannot_bind_to_a_disabled_project(database, work_tree, trace_id):
    project = code_projects.register(
        database,
        name="nous-work",
        root_path=str(work_tree),
        purpose="Phase 13",
        trace_id=trace_id,
    )

    with pytest.raises(ValueError, match="unknown or disabled project"):
        tasks.create(
            database,
            goal="edit something",
            budgets=AgentSettings().budget_snapshot(),
            project_id=project.project_id,
            trace_id=trace_id,
            enqueue=False,
        )
