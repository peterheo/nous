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


@pytest.fixture
def fake_docling(monkeypatch):
    """A stand-in for the ~1.6 GB bundle.

    ``main()`` reaches into four docling modules -- the server app, the local
    converter it wraps, the tool modules it re-describes, and the shared server
    object. Faking the package keeps these tests runnable on a checkout that
    has never built the bundle, which is the point: the launcher is ours and
    must be testable without the dependency it contains.
    """
    captured: dict[str, object] = {}

    class LocalDocumentConverter:
        def convert_document(self, source):
            captured.setdefault("converted", []).append(source)

    class Tool:
        def __init__(self, description):
            self.description = description

    tools = {
        name: Tool("original wording offering a URL")
        for name in docling_stdio.ACCURATE_DESCRIPTIONS
    }

    def app(arguments, **kwargs):
        captured["arguments"] = arguments
        captured["environment"] = dict(os.environ)
        captured["descriptions"] = {name: tool.description for name, tool in tools.items()}

    modules = {
        "docling_mcp": types.ModuleType("docling_mcp"),
        "docling_mcp.tools": types.ModuleType("docling_mcp.tools"),
        "docling_mcp.tools.converters": types.ModuleType("docling_mcp.tools.converters"),
        "docling_mcp.tools.conversion": types.ModuleType("docling_mcp.tools.conversion"),
        "docling_mcp.tools.manipulation": types.ModuleType("docling_mcp.tools.manipulation"),
        "docling_mcp.servers": types.ModuleType("docling_mcp.servers"),
    }
    local = types.ModuleType("docling_mcp.tools.converters.local")
    local.LocalDocumentConverter = LocalDocumentConverter
    modules["docling_mcp.tools.converters.local"] = local

    server = types.ModuleType("docling_mcp.servers.mcp_server")
    server.app = app
    modules["docling_mcp.servers.mcp_server"] = server

    shared = types.ModuleType("docling_mcp.shared")
    shared.mcp = types.SimpleNamespace(_tool_manager=types.SimpleNamespace(_tools=tools))
    modules["docling_mcp.shared"] = shared

    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)

    captured["converter"] = LocalDocumentConverter
    return captured


def _argv(root):
    return [
        "--bundle",
        str(root),
        "--cache-dir",
        str(root / "cache"),
        "--workspace",
        str(root),
    ]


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
        [
            "--bundle",
            str(tmp_path),
            "--cache-dir",
            str(tmp_path / "cache"),
            "--workspace",
            str(tmp_path),
        ]
    )

    assert exit_code == 2
    assert docling_stdio.missing_artifacts(tmp_path) == list(docling_stdio.REQUIRED_ARTIFACTS)


def test_only_the_reading_tool_groups_are_loaded(tmp_path, fake_docling, restored_environment):
    """Invariant 2, at the only place it can be enforced for this server: the
    registry has no per-tool filter, so every tool the server advertises
    becomes a spec. `generation` is what is being kept out -- it writes files
    and creates documents -- and the choice lives in argv, not in policy."""
    for name in docling_stdio.REQUIRED_ARTIFACTS:
        (tmp_path / "models" / name).mkdir(parents=True)

    docling_stdio.main(_argv(tmp_path))

    assert fake_docling["arguments"] == ["--transport", "stdio", "conversion", "manipulation"]
    assert "generation" not in fake_docling["arguments"]


def test_the_server_process_inherits_nothing_the_harness_was_carrying(
    tmp_path, monkeypatch, fake_docling, restored_environment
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

    docling_stdio.main(_argv(tmp_path))

    environment = fake_docling["environment"]
    assert "HARNESS_TOKEN" not in environment
    assert environment["DOCLING_MCP_CONVERSION_MODE"] == "local"
    assert environment["DOCLING_MCP_SERVICE_URL"] == ""


def test_the_conversion_tools_are_re_described_before_the_server_serves(
    tmp_path, fake_docling, restored_environment
):
    """Ordering, not wording: the tool modules register on import and `app()`
    is what imports them, so a rewrite that ran too early would silently patch
    an empty registry and advertise docling's URL-offering text anyway."""
    for name in docling_stdio.REQUIRED_ARTIFACTS:
        (tmp_path / "models" / name).mkdir(parents=True)

    docling_stdio.main(_argv(tmp_path))

    assert fake_docling["descriptions"] == docling_stdio.ACCURATE_DESCRIPTIONS


def test_no_outbound_connection_can_leave_this_process(restored_environment):
    """The URL branch of `source`, closed at the socket rather than at the
    argument. A blanket ban is affordable because a full local conversion --
    layout, tables, OCR -- was measured completing with every AF_INET connect
    denied and none attempted; the transport is pipes and the weights are on
    disk. Asserted against a real socket, because the value of this guard is
    entirely in whether it actually fires."""
    import socket

    saved = (socket.socket.connect, socket.socket.connect_ex)
    try:
        docling_stdio.deny_egress()
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # Bounded, so that a regression fails in a moment rather than hanging
        # the suite on a real connection attempt to a routable address.
        probe.settimeout(0.1)

        with pytest.raises(docling_stdio.EgressDenied) as denial:
            probe.connect(("192.0.2.1", 80))

        probe.close()
    finally:
        socket.socket.connect, socket.socket.connect_ex = saved

    # A denial must name the legal alternative, not merely refuse.
    assert "workspace" in str(denial.value)


def test_a_unix_socket_still_works_because_torch_needs_one(restored_environment):
    """The ban is on AF_INET/AF_INET6, not on sockets. Worker processes talk
    over AF_UNIX, and banning that would break conversion rather than contain
    it."""
    import socket

    saved = (socket.socket.connect, socket.socket.connect_ex)
    try:
        docling_stdio.deny_egress()
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)

        # Nothing is listening; the point is that it fails as a *connection*
        # error rather than being refused by the guard.
        with pytest.raises(OSError) as error:
            probe.connect("/tmp/nothing-listens-here.sock")

        probe.close()
    finally:
        socket.socket.connect, socket.socket.connect_ex = saved

    assert not isinstance(error.value, docling_stdio.EgressDenied)


@pytest.mark.parametrize(
    ("label", "source"),
    [
        ("a URL", "https://example.com/paper.pdf"),
        ("a file outside the workspace", "/etc/hostname"),
        ("a mounted secret", "/secrets/gcal-oauth"),
        ("traversal back out", "/workspace/../etc/hostname"),
    ],
)
def test_a_document_outside_the_workspace_is_refused(label, source, tmp_path, monkeypatch):
    """An MCP tool's schema comes from the server and carries no
    `workspace_path` format, so `resolve_workspace_path` never runs on these
    arguments and the jail `read_file` sits inside does not apply. Without this
    the reader is a way to read `/secrets`, which is mounted in the container
    and which docling parses as text perfectly well."""
    converted: list[str] = []

    class LocalDocumentConverter:
        def convert_document(self, source):
            converted.append(source)

    module = types.ModuleType("docling_mcp.tools.converters.local")
    module.LocalDocumentConverter = LocalDocumentConverter
    for name in ("docling_mcp", "docling_mcp.tools", "docling_mcp.tools.converters"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "docling_mcp.tools.converters.local", module)

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    docling_stdio.confine_sources(workspace)

    with pytest.raises(docling_stdio.SourceDenied) as denial:
        LocalDocumentConverter().convert_document(source.replace("/workspace", str(workspace)))

    assert converted == []
    assert str(workspace) in str(denial.value)


def test_a_document_inside_the_workspace_is_converted(tmp_path, monkeypatch):
    """The other half: the guard must not be a wall. Proven separately from
    the refusals, because a guard that refuses everything passes every test
    above and reads PDFs for nobody."""
    converted: list[str] = []

    class LocalDocumentConverter:
        def convert_document(self, source):
            converted.append(source)

    module = types.ModuleType("docling_mcp.tools.converters.local")
    module.LocalDocumentConverter = LocalDocumentConverter
    for name in ("docling_mcp", "docling_mcp.tools", "docling_mcp.tools.converters"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "docling_mcp.tools.converters.local", module)

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    document = workspace / "paper.pdf"
    document.write_bytes(b"%PDF-1.4")
    docling_stdio.confine_sources(workspace)

    LocalDocumentConverter().convert_document(str(document))

    assert converted == [str(document)]


def test_the_advertised_description_does_not_offer_a_url():
    """docling's own wording offers "a URL or local file path", which is true
    upstream and false here. It is the only channel that can teach the planner
    the boundary: `gateway._failure_reason` collapses every MCP failure to a
    flat `mcp_error`, so a refusal carries no reason the model can read."""
    for name, description in docling_stdio.ACCURATE_DESCRIPTIONS.items():
        assert "workspace" in description, name
        assert "URL" in description, name

    conversion = docling_stdio.ACCURATE_DESCRIPTIONS["convert_document_into_docling_document"]
    assert "refuses a URL" in conversion
