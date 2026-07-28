"""Third-party imports stay where they were ratified.

Two dependencies are allowlisted only for a specific package, and the
confinement is what the allowlist entry actually bought:

* ``mcp`` under ``harness/mcp/`` — MCP protocol handling does not leak into
  the store, the gateway, or the agent.
* ``langgraph`` and ``langchain_core`` under ``harness/agent/`` — and with
  them ``langsmith``, which pulls ``requests``: a second HTTP stack that
  does not route through ``harness/tools/egress`` and so inherits neither
  the host allowlist nor DNS pinning.

This is the successor to the ``tests/m18`` scan named in the root CLAUDE.md.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[2] / "harness"

CONFINED = {
    "mcp": "harness/mcp",
    "langgraph": "harness/agent",
    "langchain_core": "harness/agent",
    # Never imported anywhere in harness/: it is the transitive dependency
    # whose default destination is api.smith.langchain.com.
    "langsmith": None,
    # The second HTTP stack. `httpx` is the allowlisted one.
    "requests": None,
}


def imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


@pytest.mark.parametrize(("package", "permitted"), sorted(CONFINED.items(), key=lambda x: x[0]))
def test_a_confined_dependency_is_imported_only_where_it_was_ratified(package, permitted):
    offenders = [
        str(path.relative_to(HARNESS.parent))
        for path in sorted(HARNESS.rglob("*.py"))
        if package in imported_roots(path)
        and (permitted is None or not str(path.relative_to(HARNESS.parent)).startswith(permitted))
    ]

    assert offenders == [], (
        f"{package} may only be imported under {permitted or 'nowhere in harness/'}"
    )


def test_the_model_interface_is_our_own_protocol_not_langchains():
    """``LLMProvider`` stays the model interface: no ``BaseChatModel``, no
    langchain provider package. Adopting one would move model configuration
    out of ``config.toml`` and out of the egress path."""
    offenders = [
        str(path.relative_to(HARNESS.parent))
        for path in sorted(HARNESS.rglob("*.py"))
        if "BaseChatModel" in path.read_text(encoding="utf-8")
    ]

    assert offenders == []


def test_the_default_run_collects_nothing_that_touches_a_real_endpoint():
    """The other half of "no test in the default run touches the network":
    every module under ``tests/live/`` is auto-marked and deselected. Asserted
    by running collection rather than trusting the marker, because a change to
    ``pytest_collection_modifyitems`` would otherwise silently start running
    ceremonies on every commit.
    """
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[2]

    def collect(*arguments: str) -> str:
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--collect-only", *arguments],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        ).stdout

    default = collect("tests/live")
    opted_in = collect("-m", "live", "tests/live")

    assert "tests/live/" not in default, f"a live test was selected by default:\n{default}"
    assert "tests/live/test_commissioning.py::" in opted_in, "-m live selects nothing"


def test_langsmith_tracing_is_switched_off_explicitly_in_the_test_environment():
    """Never left to a dependency default. Asserted here rather than trusted
    because the default is "on and phoning home"."""
    import os

    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert os.environ["LANGCHAIN_TRACING_V2"] == "false"

    conftest = (Path(__file__).resolve().parents[1] / "conftest.py").read_text(encoding="utf-8")
    assert 'os.environ["LANGSMITH_TRACING"] = "false"' in conftest
    assert 'os.environ["LANGCHAIN_TRACING_V2"] = "false"' in conftest
