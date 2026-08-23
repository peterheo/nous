"""Fixtures shared across `tests/integration/`.

`runtime` lives here rather than in `tests/support/` because it is a pytest
fixture: fixtures resolve by name from the requesting module, its plugins, and
its conftest chain, and a conftest fixture is available to every test in this
directory without an explicit import — unlike a fixture imported by name,
which collides with its own use as a test's parameter name under ruff's F811.
"""

from __future__ import annotations

import pytest

from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway


@pytest.fixture
def runtime(database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "note.txt").write_text("hello", encoding="utf-8")
    registry = build_registry(write_file_max_bytes=262144)
    return database, registry, ToolGateway(database, registry, workspace)
