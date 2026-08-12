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

Configuration is argv-only, matching the other servers under ``servers/``:

    docling_stdio.py --bundle /opt/docling-mcp --cache-dir /data/...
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

    # Imported only after the environment is in place: docling-mcp builds its
    # settings object at import time, so an import above this line would read
    # the inherited environment and pin REMOTE mode for the process lifetime.
    from docling_mcp.servers.mcp_server import app

    app(["--transport", "stdio", *TOOL_GROUPS], standalone_mode=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
