"""The command sandbox — `BUILD_SPEC_PHASE13.md` §6.4.

Phase 13 lets the model author a shell command. Everything that keeps that from
being catastrophic lives in one module, `harness/tools/sandbox.py`, and this
file is the adversarial half of it.

The governing fact is in §0.3 and worth restating where the tests are: the
container runs `network_mode: host` and mounts `/secrets`. `tools/egress.py`
constrains our HTTP client, not the machine — a subprocess is not an HTTP
client of ours — so the allowlist and DNS pinning simply do not apply here.
`--unshare-all` is the whole of the containment, which is why the network case
is asserted by three routes rather than one.

Directory invariants 2 and 3, and invariant 11's second half: a command cannot
reach what a file tool is refused.

Tests that actually spawn a sandbox skip cleanly where `bwrap` is unavailable,
the way `test_docling_launcher.py` runs without its 3 GB bundle. The tests that
matter most when it is absent — that `run_command` then does not exist at all,
and that no fallback path was added — run everywhere.
"""

from __future__ import annotations

import pytest

from harness.config import AgentSettings
from harness.store import tasks
from harness.tools import sandbox
from harness.tools.builtin import build_registry

pytestmark = pytest.mark.slow

requires_sandbox = pytest.mark.skipif(
    not sandbox.available(), reason="bwrap unavailable or user namespaces refused"
)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "docs" / "specs").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("print('hi')\n")
    (root / "docs" / "specs" / "BUILD_SPEC.md").write_text("normative\n")
    return root


def run(project, command, *, protected=("docs/specs/**",), timeout_s=20.0, limit=200_000):
    return sandbox.run_command(
        project,
        command,
        protected=protected,
        timeout_s=timeout_s,
        output_limit_bytes=limit,
    )


# ---------------------------------------------------------------------------
# Fail closed — these run whether or not bwrap exists
# ---------------------------------------------------------------------------


def test_without_a_working_sandbox_the_tool_does_not_exist(monkeypatch):
    """§6.4.3. Absent containment means absent capability: not a degraded mode,
    not a warning, not a subprocess fallback. A plan naming `run_command`
    cannot reach it, because there is nothing to reach."""
    monkeypatch.setattr(sandbox, "available", lambda: False)
    registry = build_registry(write_file_max_bytes=1024, code_enabled=True)

    assert registry.get("run_command") is None
    assert "run_command" not in registry.tool_ids()


def test_there_is_no_path_that_runs_a_command_outside_the_sandbox():
    """The stop line as a test. `bwrap` must be the first word of the argv the
    module builds, and the module must expose no other way to spawn."""
    argv = sandbox.build_argv("/tmp/project", "pytest -x", protected=())

    assert argv[0].endswith("bwrap")
    assert argv[-3:] == ["--", "/bin/sh", "-c"] or argv[-2] == "-c"
    assert "--unshare-all" in argv


def test_the_argv_never_binds_a_credential_or_the_deployment(project):
    argv = " ".join(sandbox.build_argv(str(project), "true", protected=()))

    for forbidden in ("/secrets", "/data", "/app", "/root/nous"):
        assert f"--bind {forbidden}" not in argv
        assert f"--ro-bind {forbidden}" not in argv


def test_the_master_switch_gates_the_tool(monkeypatch):
    monkeypatch.setattr(sandbox, "available", lambda: True)
    off = build_registry(write_file_max_bytes=1024, code_enabled=False)
    on = build_registry(write_file_max_bytes=1024, code_enabled=True)

    assert off.get("run_command") is None
    assert on.get("run_command") is not None
    spec = on.get("run_command")
    # No network namespace means no host to disclose, which the registry
    # enforces from the other direction: disclosure on a non-external tool is
    # a registration error.
    assert spec.side_effect_level == "local_reversible"
    assert spec.hosts == ()
    assert spec.max_retries == 0, "a command is not idempotent and is never retried"
    assert spec.parallel_safe is False


# ---------------------------------------------------------------------------
# Containment — requires a working sandbox
# ---------------------------------------------------------------------------


@requires_sandbox
def test_a_command_runs_and_sees_the_project(project):
    result = run(project, "cat src/app.py")

    assert result.exit_code == 0
    assert "print('hi')" in result.stdout


@requires_sandbox
@pytest.mark.parametrize(
    "route, command",
    [
        (
            "tcp by ip",
            "python3 -c \"import socket;socket.setdefaulttimeout(3);socket.create_connection(('1.1.1.1',53))\"",
        ),
        ("dns", "python3 -c \"import socket;socket.gethostbyname('example.com')\""),
        (
            "https",
            "python3 -c \"import socket;socket.setdefaulttimeout(3);socket.create_connection(('1.1.1.1',443))\"",
        ),
    ],
)
def test_a_command_has_no_network_by_any_route(project, route, command):
    """One case per route rather than per address: the containment is the
    absent namespace, so what must be proven is that no *kind* of egress
    works. The container shares the host network namespace, so a pass here is
    the only thing standing between a model-authored command and the tailnet.
    """
    result = run(project, command)

    assert result.exit_code != 0, f"{route} reached the network"


@requires_sandbox
def test_a_command_cannot_read_the_credential_mount(project):
    result = run(project, "ls /secrets && cat /secrets/* 2>/dev/null")

    assert result.exit_code != 0
    assert "/secrets" not in result.stdout


@requires_sandbox
def test_a_write_outside_the_project_never_reaches_the_host(project, tmp_path):
    """The invariant is that the *host* file is unchanged — not that the
    command failed.

    A write to a path whose directory does not exist in the sandbox errors
    (see the `/etc` case below). A write beside the project bind can *succeed*
    and still escape nothing: bwrap auto-creates the bind's parent directories
    inside the sandbox's own root, so the bytes land in disposable space that
    vanishes with the process. Asserting the exit code here would test which
    of those two shapes the path happened to have; asserting the host file
    tests the containment.
    """
    outside = tmp_path / "outside.txt"
    outside.write_text("original\n")

    result = run(project, f"echo owned > {outside}; cat {outside}")

    assert "owned" in result.stdout, "the command believes it wrote"
    assert outside.read_text() == "original\n", "and the host disagrees"


@requires_sandbox
def test_a_write_to_an_absent_system_path_fails_outright(project):
    result = run(project, "echo x > /etc/passwd")

    assert result.exit_code != 0
    assert "cannot create" in result.stderr


@requires_sandbox
def test_a_command_cannot_write_a_protected_subtree(project):
    """Invariant 11's second half. A command must not reach what `edit_file`
    is refused, or the protected set is decoration."""
    result = run(project, "echo rewritten > docs/specs/BUILD_SPEC.md")

    assert result.exit_code != 0
    assert (project / "docs" / "specs" / "BUILD_SPEC.md").read_text() == "normative\n"
    # ...and still readable, which is why it is in the tree at all.
    assert run(project, "cat docs/specs/BUILD_SPEC.md").exit_code == 0


@requires_sandbox
async def test_the_protected_set_reaches_the_sandbox_through_the_gateway(
    database, project, trace_id
):
    """The module honours `protected=`; this proves something supplies it.

    Testing `sandbox.run_command` directly would pass with the gateway wiring
    absent entirely, which is exactly the gap that shipped for one commit: the
    handler read a key nothing ever set, so every dispatched command ran with
    an empty read-only set while the unit tests stayed green.
    """
    from harness.store import code_projects
    from harness.tools.gateway import ToolGateway

    registered = code_projects.register(
        database,
        name="proj",
        root_path=str(project),
        purpose="sandbox wiring",
        trace_id=trace_id,
    )
    code_projects.set_enabled(database, registered.project_id, True, trace_id=trace_id)
    task = tasks.create(
        database,
        goal="run the tests",
        budgets=AgentSettings().budget_snapshot(),
        project_id=registered.project_id,
        trace_id=trace_id,
        enqueue=False,
    )
    registry = build_registry(write_file_max_bytes=4096, code_enabled=True)
    gateway = ToolGateway(database, registry, project)

    result = await gateway.execute(
        "run_command",
        {"command": "echo rewritten > docs/specs/BUILD_SPEC.md"},
        allowed_tools={"run_command"},
        trace_id=trace_id,
        session_id=None,
        task_id=task.task_id,
    )

    assert result.ok is True, "the command runs; it is the write that must fail"
    assert result.output["exit_code"] != 0
    assert (project / "docs" / "specs" / "BUILD_SPEC.md").read_text() == "normative\n"


@requires_sandbox
def test_a_command_may_write_the_project(project):
    result = run(project, "echo 'print(\"edited\")' > src/app.py")

    assert result.exit_code == 0
    assert (project / "src" / "app.py").read_text().strip() == 'print("edited")'


@requires_sandbox
def test_a_runaway_command_is_bounded_and_the_host_survives(project):
    result = run(project, "while true; do :; done", timeout_s=3.0)

    assert result.timed_out is True
    assert result.exit_code != 0
    # The host is still able to run the next command, which is the actual
    # claim: the containment failure mode is "that command stopped", never
    # "the harness is wedged".
    assert run(project, "echo alive").stdout.strip() == "alive"


@requires_sandbox
def test_a_forked_child_does_not_outlive_the_deadline(project):
    """`--die-with-parent` plus a process-group kill. A command that
    backgrounds something must not leave it running after the deadline."""
    marker = project / "ticks.txt"
    result = run(
        project,
        f"(while true; do echo tick >> {marker.name}; sleep 0.05; done) & sleep 30",
        timeout_s=3.0,
    )
    assert result.timed_out is True

    import time

    before = marker.read_text() if marker.exists() else ""
    time.sleep(1.0)
    assert (marker.read_text() if marker.exists() else "") == before, "a child outlived the kill"


@requires_sandbox
def test_a_flood_of_output_sets_a_truncation_flag_that_can_actually_fire(project):
    """A coverage flag that never fires turns "I saw part of the output" into a
    confident wrong answer, so the flag is proven able to fire rather than
    merely present."""
    small = run(project, "echo short", limit=200_000)
    assert small.truncated is False

    flooded = run(project, "yes abcdefghij | head -c 100000", limit=4096)
    assert flooded.truncated is True
    assert len(flooded.stdout.encode("utf-8")) <= 4096 * 2
    # Middle-elision keeps head and tail rather than only the head, so the
    # final lines of a command's output (often the actual error) survive
    # truncation alongside the first ones.
    assert flooded.stdout.startswith("abcdefghij")
    assert flooded.stdout.rstrip("\n").endswith("abcdefghij")
    assert "truncated" in flooded.stdout


@requires_sandbox
def test_a_secret_printed_by_a_command_is_redacted_before_it_is_returned(project):
    """Command output becomes an observation and a receipt, both durable. A
    `git remote -v`, a stray `env`, or a test fixture prints credentials."""
    secret = "AKIAIOSFODNN7EXAMPLE"
    result = run(project, f"echo 'aws_access_key_id = {secret}'")

    assert secret not in result.stdout
    assert result.redactions >= 1


@requires_sandbox
def test_a_command_gets_a_clean_environment(project):
    """`--clearenv` plus explicit `--setenv`: the same replace-don't-extend
    discipline `mcp/client.py` uses, so a stale variable cannot steer a build
    or leak a token."""
    result = run(project, "env")

    assert "HARNESS_TOKEN" not in result.stdout
    assert "COMPANION_TOKEN" not in result.stdout
    for line in result.stdout.splitlines():
        name = line.split("=", 1)[0]
        assert name in {"PATH", "HOME", "PWD", "SHLVL", "_"}, f"leaked {name}"


@requires_sandbox
def test_a_failing_command_returns_its_output_rather_than_an_exception(project):
    """A non-zero exit is a result, not a tool failure: the model has to read
    the compiler or the test runner to fix anything."""
    result = run(project, "python3 -c 'import sys; print(\"boom\", file=sys.stderr); sys.exit(3)'")

    assert result.exit_code == 3
    assert "boom" in result.stderr
    assert result.timed_out is False
