"""docling-stdio: launcher pinning docling-mcp to local, offline, read-only use.

Operator-written first-party launcher for the one third-party stdio MCP server
attached to this deployment (DECISIONS.md 2026-08-12). It is *not* a bridge: it
speaks no JSON-RPC of its own. It exists because every safety property docling
-mcp has here is an environment variable that would otherwise be typed once, by
hand, into an ``mcp add --env`` line and never seen again.

What it pins, by construction:

- **Local conversion only.** ``docling-mcp`` defaults to REMOTE mode, which
  ships every document -- including local files -- to a ``docling-serve``
  endpoint. Mode is forced to ``local`` and the service URL is blanked, so a
  stale environment cannot turn a local read into an upload.
- **No model download.** ``HF_HUB_OFFLINE``/``TRANSFORMERS_OFFLINE`` are set
  and the layout/table/OCR weights are read from the bundle's own artifacts
  directory, which is mounted read-only. A missing artifact is a startup
  failure here, not a silent fetch from huggingface.co at first call.
- **Reading tools only.** ``conversion`` and ``manipulation`` are loaded;
  ``generation`` is not, because ``save_docling_document`` writes files and
  ``page_thumbnail`` returns image blocks the observation path would drop.
- **Writes stay inside one workspace directory.** ``CACHE_DIR`` is argv-given
  and created here, so docling never falls back to the ``_cache`` directory it
  otherwise creates inside its own site-packages -- which is mounted read-only.
- **No torch compilation.** The runtime image carries no C++ compiler, and
  TorchDynamo's inductor backend fails the first conversion without this.

The environment is *replaced*, not extended: only the variables named below
reach the server process, so nothing the harness happens to be carrying (a
bearer token, a proxy, a HuggingFace credential) is inherited.

- **No network, and no document outside the workspace.** The `source`
  parameter of the conversion tool accepts "a URL or local file path", and
  neither branch is bounded by the harness: a URL is fetched by docling
  outside `harness/tools/egress.py`, and an absolute path is read outside the
  jail `read_file` sits in, because an MCP schema carries no `workspace_path`
  format for the gateway to act on. ``deny_egress`` and ``confine_sources``
  close both, and cost nothing -- a full local conversion was measured with
  every outbound connect denied and none attempted.

Configuration is argv-only, matching the other servers under ``servers/``:

    docling_stdio.py --bundle /opt/docling-mcp --cache-dir /data/... \
        --workspace /data/harness-workspace
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Read-only tool groups. `generation` is deliberately absent: it writes files
# and mutates documents. Adding one needs a DECISIONS.md entry, because a tool
# group is a capability grant and the registry has no per-tool filter.
TOOL_GROUPS = ("conversion", "manipulation")


class EgressDenied(RuntimeError):  # noqa: N818 - matches tools/egress.py, the same domain term
    """An outbound connection was attempted by a process that must not make one."""


class SourceDenied(ValueError):  # noqa: N818 - reads as the denial it records
    """A conversion source outside the workspace, or not a local file at all."""


def deny_egress() -> None:
    """Refuse every outbound TCP connection from this process.

    `convert_document_into_docling_document` takes "a URL or local file path"
    in one `source` parameter, and docling fetches a URL itself -- egress that
    never reaches `harness/tools/egress.py`, inheriting neither the host
    allowlist nor DNS pinning. Argument validation alone would leave that to
    whatever else in ~1.6 GB of dependencies decides to open a socket.

    A blanket ban is available because it costs nothing: a full local
    conversion -- layout, table structure, and OCR -- was measured completing
    with every AF_INET/AF_INET6 connect denied and not one attempt made. The
    transport is stdio (pipes), the weights are on disk, and `HF_HUB_OFFLINE`
    stops the resolver. AF_UNIX is left alone; torch uses it between workers.
    """
    import socket

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def guard(method):
        def connect(self, address, *arguments):
            if self.family in (socket.AF_INET, socket.AF_INET6):
                raise EgressDenied(
                    f"egress denied: this document reader has no network. "
                    f"Refused a connection to {address!r}. Pass a file path "
                    f"inside the workspace instead of a URL; download the file "
                    f"first if it is remote."
                )
            return method(self, address, *arguments)

        return connect

    socket.socket.connect = guard(real_connect)
    socket.socket.connect_ex = guard(real_connect_ex)


def confine_sources(workspace: Path) -> None:
    """Require every converted document to be a file inside the workspace.

    The other half of the same parameter. An MCP tool's schema comes from the
    server and carries no `workspace_path` format, so `resolve_workspace_path`
    in `harness/tools/gateway.py` never runs on these arguments and the jail
    that `read_file` sits inside does not apply here. Without this, an absolute
    path is read: `/secrets` is mounted in this container, and docling parses
    plain text perfectly well.

    `LocalDocumentConverter.convert_document` is the single choke point --
    `convert_directory` calls it per file -- so one wrapper covers both
    conversion tools.
    """
    from docling_mcp.tools.converters.local import LocalDocumentConverter

    root = workspace.resolve()
    unwrapped = LocalDocumentConverter.convert_document

    def convert_document(self, source: str):
        checked = str(source).strip("\"'")
        if "://" in checked:
            raise SourceDenied(
                f"refused {checked!r}: this reader opens local files only, and "
                f"has no network to fetch a URL with. Save the document under "
                f"{root} and pass its path."
            )
        resolved = Path(checked).resolve()
        if not resolved.is_relative_to(root):
            raise SourceDenied(
                f"refused {checked!r}: outside the workspace. Readable "
                f"documents live under {root}; pass a path inside it."
            )
        return unwrapped(self, str(resolved))

    LocalDocumentConverter.convert_document = convert_document


# What each conversion tool actually does *here*, replacing docling's own
# wording. Its descriptions are accurate for the upstream project and wrong for
# this deployment -- they offer a URL, which `deny_egress` and
# `confine_sources` refuse. Correcting them is the only channel that can teach
# the planner the boundary: `gateway._failure_reason` collapses every MCP
# failure to a flat `mcp_error` (deliberately -- the text is server-authored),
# so a refusal arrives with no reason attached and the model cannot learn from
# it. Better that it never forms the intent.
ACCURATE_DESCRIPTIONS = {
    "convert_document_into_docling_document": (
        "Convert one local document (PDF, DOCX, PPTX, XLSX, HTML) into structured text "
        "and cache it, returning output.document_key. The source MUST be an absolute "
        "path to a file inside the workspace: this reader has no network and refuses a "
        "URL, so download a remote document with another tool and save it first. Slow "
        "-- tens of seconds per document. Read the result with "
        "get_overview_of_document_anchors, then get_text_of_document_item_at_anchor."
    ),
    "convert_directory_files_into_docling_document": (
        "Convert every file in one local workspace directory, returning a document_key "
        "per file. The source MUST be an absolute path to a directory inside the "
        "workspace; URLs and paths outside it are refused. Prefer converting a single "
        "named file: this reads the whole directory and costs tens of seconds per file."
    ),
}


def describe_accurately() -> None:
    """Replace the advertised descriptions of the conversion tools.

    A description is server-authored content that reaches the snapshot hash, so
    changing one is a schema change by design: relaxed policies revert until
    the next connect records the new hash (Phase 5 §6.6). That is the intended
    cost, and the ceremony in `deploy/docling-mcp/README.md` accounts for it.
    """
    # The tool modules register on import, and `app()` is what imports them --
    # so patching before this would find an empty registry. Importing here is
    # safe and idempotent: `app()` re-imports from the module cache, and the
    # `@mcp.tool` decorators have already run.
    import docling_mcp.tools.conversion  # noqa: F401
    import docling_mcp.tools.manipulation  # noqa: F401
    from docling_mcp.shared import mcp

    tools = mcp._tool_manager._tools
    for name, description in ACCURATE_DESCRIPTIONS.items():
        tool = tools.get(name)
        if tool is not None:
            tool.description = description


# Every artifact the pipeline may load. Named rather than globbed so a bundle
# that half-downloaded fails at startup with the missing name, instead of at
# the first conversion with a stack trace from inside torch.
REQUIRED_ARTIFACTS = (
    "docling-project--docling-layout-heron",
    "docling-project--docling-models",
    "RapidOcr",
)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="docling-stdio", add_help=False)
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--workspace", required=True)
    return parser.parse_args(argv)


def build_environment(*, bundle: Path, cache_dir: Path) -> dict[str, str]:
    """Return the complete environment the docling-mcp process may see.

    Complete, not additional: the caller replaces ``os.environ`` with this.
    """
    return {
        # Local conversion. `SERVICE_URL` is blanked rather than omitted so an
        # inherited value cannot re-enable the remote path, and the fallback
        # that would silently retry remotely is off.
        "DOCLING_MCP_CONVERSION_MODE": "local",
        "DOCLING_MCP_SERVICE_URL": "",
        "DOCLING_MCP_FALLBACK_TO_LOCAL": "false",
        # OCR on: a scanned PDF is the case a text extractor gets wrong
        # silently, by returning nothing and looking like an empty document.
        "DOCLING_MCP_DO_OCR": "true",
        "DOCLING_MCP_DO_TABLE_STRUCTURE": "true",
        # Images are dropped: the observation path keeps text blocks and
        # counts the rest as omitted, so carrying them costs memory for
        # nothing.
        "DOCLING_MCP_KEEP_IMAGES": "false",
        # Weights come from the read-only bundle, never the network.
        "DOCLING_ARTIFACTS_PATH": str(bundle / "models"),
        "HF_HOME": str(bundle / "hf-cache"),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        # Both spellings matter: `CACHE_DIR` is docling-mcp's own (unprefixed)
        # save location, `DOCLING_CACHE_DIR` is docling's.
        "CACHE_DIR": str(cache_dir),
        "DOCLING_CACHE_DIR": str(cache_dir),
        # No C++ compiler in the runtime image; without this the first
        # conversion dies inside torch._inductor.
        "TORCHDYNAMO_DISABLE": "1",
        # A document conversion must not starve the API and the agent loop of
        # every core on the box.
        "OMP_NUM_THREADS": "4",
        "MKL_NUM_THREADS": "4",
        # Deterministic, minimal process shape.
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(cache_dir),
        "TMPDIR": str(cache_dir / "tmp"),
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def missing_artifacts(bundle: Path) -> list[str]:
    """Names of required model artifacts absent from the bundle."""
    models = bundle / "models"
    return [name for name in REQUIRED_ARTIFACTS if not (models / name).exists()]


def main(argv: list[str] | None = None) -> int:
    arguments = _parse_args(list(sys.argv[1:] if argv is None else argv))
    bundle = Path(arguments.bundle)
    cache_dir = Path(arguments.cache_dir)

    absent = missing_artifacts(bundle)
    if absent:
        # Refuse rather than start. Starting would work until the first
        # conversion, then fail inside the model loader with HF_HUB_OFFLINE
        # set -- a confusing failure at call time instead of an obvious one at
        # `mcp test` time.
        print(
            "docling-stdio: bundle is incomplete, missing "
            + ", ".join(absent)
            + f" under {bundle / 'models'}; rebuild with deploy/docling-mcp/build.sh",
            file=sys.stderr,
        )
        return 2

    (cache_dir / "tmp").mkdir(parents=True, exist_ok=True)

    os.environ.clear()
    os.environ.update(build_environment(bundle=bundle, cache_dir=cache_dir))

    # docling-mcp's settings read a `.env` file resolved against the working
    # directory, which would otherwise be the harness's own -- a file dropped
    # there could re-enable remote conversion despite everything set above.
    # Move to the directory this launcher owns and keeps empty of one.
    os.chdir(cache_dir)

    # Installed before any docling import, so an import-time fetch is refused
    # too, not only a call-time one.
    deny_egress()

    # Imported only after the environment is in place: docling-mcp builds its
    # settings object at import time, so an import above this line would read
    # the inherited environment and pin REMOTE mode for the process lifetime.
    from docling_mcp.servers.mcp_server import app

    confine_sources(Path(arguments.workspace))
    describe_accurately()

    app(["--transport", "stdio", *TOOL_GROUPS], standalone_mode=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
