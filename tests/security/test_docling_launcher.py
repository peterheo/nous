"""The one third-party stdio MCP server, and the launcher that contains it.

`docling-mcp` is the first server attached here that the operator did not
write (DECISIONS.md 2026-08-12). Its defaults are wrong for this deployment in
one specific and expensive way: conversion mode defaults to REMOTE, which
uploads every document -- including a local file the operator only wanted
parsed -- to a `docling-serve` endpoint, and a first call with no cached
weights fetches them from huggingface.co. Neither path crosses
`harness/tools/egress.py`, because a stdio server is a subprocess and not an
HTTP client of ours.

`servers/docling_stdio.py` is the containment, so these tests hold it to
directory invariants 2 and 3: the tool set is closed, and egress is denied by
default. They test the launcher rather than docling -- attacks against a
dependency are explicitly out of scope here -- which is also why they run
without the ~3 GB bundle installed.
"""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path

import docling_stdio
import pytest


@pytest.fixture
def restored_environment():
    """Undo the launcher's ``os.environ.clear()``.

    ``monkeypatch`` records individual set/delete calls and cannot restore an
    environment cleared wholesale, so a test that runs ``main()`` would strip
    the process environment for every test after it -- which is how this
    fixture was found: the offline run lost ``LANGSMITH_TRACING`` and
    ``test_import_confinement`` failed several files later.
    """
    saved = dict(os.environ)
    working_directory = os.getcwd()
    try:
        yield
    finally:
        os.chdir(working_directory)
        os.environ.clear()
        os.environ.update(saved)


def test_a_document_is_parsed_locally_and_never_uploaded_to_a_conversion_service():
    """Invariant 3, in the shape this dependency breaks it: the default mode
    ships local files to a remote service. Three settings hold the local
    path -- the mode, a blanked service URL so an inherited one cannot be
    picked up, and the fallback that would otherwise retry remotely."""
    environment = docling_stdio.build_environment(
        bundle=Path("/opt/docling-mcp"),
        cache_dir=Path("/data/harness-workspace/.docling"),
    )

    assert environment["DOCLING_MCP_CONVERSION_MODE"] == "local"
    assert environment["DOCLING_MCP_SERVICE_URL"] == ""
    assert environment["DOCLING_MCP_FALLBACK_TO_LOCAL"] == "false"


def test_model_weights_are_read_from_the_bundle_and_never_fetched():
    """The other egress path: a model resolver that downloads on a cache miss.
    Offline flags plus a bundle-local artifacts directory close it."""
    from pathlib import Path

    environment = docling_stdio.build_environment(
        bundle=Path("/opt/docling-mcp"), cache_dir=Path("/tmp/cache")
    )

    assert environment["DOCLING_ARTIFACTS_PATH"] == "/opt/docling-mcp/models"
    assert environment["HF_HUB_OFFLINE"] == "1"
    assert environment["TRANSFORMERS_OFFLINE"] == "1"


def test_an_incomplete_bundle_refuses_to_start_instead_of_reaching_for_weights(tmp_path):
    """Refusal at `mcp test` time, not at the first conversion. With the
    offline flags set, a missing artifact would otherwise surface as a stack
    trace from inside the model loader on a call the operator is waiting on --
    and the temptation then is to unset the flag."""
    (tmp_path / "models").mkdir()

    exit_code = docling_stdio.main(
        ["--bundle", str(tmp_path), "--cache-dir", str(tmp_path / "cache")]
    )

    assert exit_code == 2
    assert docling_stdio.missing_artifacts(tmp_path) == list(docling_stdio.REQUIRED_ARTIFACTS)


def test_only_the_reading_tool_groups_are_loaded(tmp_path, monkeypatch, restored_environment):
    """Invariant 2, at the only place it can be enforced for this server: the
    registry has no per-tool filter, so every tool the server advertises
    becomes a spec. `generation` is what is being kept out -- it writes files
    and creates documents -- and the choice lives in argv, not in policy."""
    for name in docling_stdio.REQUIRED_ARTIFACTS:
        (tmp_path / "models" / name).mkdir(parents=True)
    seen: dict[str, object] = {}

    def app(arguments, **kwargs):
        seen["arguments"] = arguments
        seen["environment"] = dict(os.environ)

    monkeypatch.setitem(
        sys.modules,
        "docling_mcp",
        types.ModuleType("docling_mcp"),
    )
    monkeypatch.setitem(
        sys.modules,
        "docling_mcp.servers",
        types.ModuleType("docling_mcp.servers"),
    )
    module = types.ModuleType("docling_mcp.servers.mcp_server")
    module.app = app
    monkeypatch.setitem(sys.modules, "docling_mcp.servers.mcp_server", module)
    monkeypatch.chdir(tmp_path)

    docling_stdio.main(["--bundle", str(tmp_path), "--cache-dir", str(tmp_path / "cache")])

    assert seen["arguments"] == ["--transport", "stdio", "conversion", "manipulation"]
    assert "generation" not in seen["arguments"]


def test_the_server_process_inherits_nothing_the_harness_was_carrying(
    tmp_path, monkeypatch, restored_environment
):
    """The environment is replaced, not extended. A stdio server runs as our
    OS user (RISKS.md, unsandboxed stdio); handing it the harness's bearer
    token, a proxy, or a HuggingFace credential would widen that reach for no
    reason -- and one of those variables is exactly how remote mode gets
    switched back on."""
    for name in docling_stdio.REQUIRED_ARTIFACTS:
        (tmp_path / "models" / name).mkdir(parents=True)
    monkeypatch.setenv("HARNESS_TOKEN", "secret-bearer-token")
    monkeypatch.setenv("DOCLING_MCP_CONVERSION_MODE", "remote")
    monkeypatch.setenv("DOCLING_MCP_SERVICE_URL", "https://docling.example.test")
    seen: dict[str, object] = {}

    def app(arguments, **kwargs):
        seen["environment"] = dict(os.environ)

    for name in ("docling_mcp", "docling_mcp.servers"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    module = types.ModuleType("docling_mcp.servers.mcp_server")
    module.app = app
    monkeypatch.setitem(sys.modules, "docling_mcp.servers.mcp_server", module)
    monkeypatch.chdir(tmp_path)

    docling_stdio.main(["--bundle", str(tmp_path), "--cache-dir", str(tmp_path / "cache")])

    environment = seen["environment"]
    assert "HARNESS_TOKEN" not in environment
    assert environment["DOCLING_MCP_CONVERSION_MODE"] == "local"
    assert environment["DOCLING_MCP_SERVICE_URL"] == ""
