#!/usr/bin/env bash
# Build the docling-mcp bundle the harness spawns as a stdio MCP server.
#
# The bundle is NOT baked into nous-harness:latest and NOT installed into the
# harness virtualenv. Both were considered and rejected:
#
#   * Into the harness venv -- docling-mcp pulls torch, transformers, and
#     docling-ibm-models. The dependency allowlist in CLAUDE.md exists to keep
#     that surface out of the process that holds the database and the egress
#     gateway. An MCP server is a separate process precisely so it does not
#     have to be a dependency.
#   * Baked into the image -- ~1.6 GB of wheels and 1.3 GB of weights on every
#     `docker compose build`, for a capability most rebuilds do not touch.
#
# So it is built once, here, into a host directory that compose mounts
# read-only at the same absolute path the mcp_servers row names. It is built
# INSIDE python:3.12-slim -- the base of nous-harness -- because a venv is not
# relocatable across interpreters: one built by the host's Python resolves to a
# host interpreter path that does not exist in the container.
#
# Usage:  deploy/docling-mcp/build.sh [bundle-dir]     (default /opt/docling-mcp)
# Re-runnable; ~3 GB and roughly ten minutes on a cold cache.

set -euo pipefail

BUNDLE="${1:-/opt/docling-mcp}"
IMAGE="python:3.12-slim"
DOCLING_MCP_VERSION="3.0.0"

mkdir -p "${BUNDLE}"

echo "==> building venv312 in ${IMAGE} (ABI must match nous-harness)"
docker run --rm -v "${BUNDLE}:/bundle" -e DOCLING_MCP_VERSION="${DOCLING_MCP_VERSION}" "${IMAGE}" sh -eu -c '
    pip install --no-cache-dir --quiet uv
    rm -rf /bundle/venv312
    uv venv --python /usr/local/bin/python3.12 /bundle/venv312

    # CPU wheels deliberately: the GPU on this box serves llama.cpp, and a
    # document conversion must not contend for VRAM with generation.
    uv pip install --python /bundle/venv312/bin/python \
        --index-strategy unsafe-best-match \
        --extra-index-url https://download.pytorch.org/whl/cpu \
        "docling-mcp[local]==${DOCLING_MCP_VERSION}"

    # rapidocr pulls opencv-python, which links libxcb/libGL -- absent from a
    # slim image and pointless for a headless pipeline. The headless build is
    # the same library without the GUI backends; without this swap the first
    # conversion dies with "libxcb.so.1: cannot open shared object file".
    uv pip uninstall --python /bundle/venv312/bin/python opencv-python
    uv pip install --python /bundle/venv312/bin/python opencv-python-headless

    /bundle/venv312/bin/python -c "import docling_mcp, docling, cv2, torch; print(\"import ok\", torch.__version__)"
'

echo "==> prefetching model weights into ${BUNDLE}/models"
# Downloaded now so the server never needs the network at call time; the
# launcher sets HF_HUB_OFFLINE=1 and refuses to start if these are missing.
docker run --rm -v "${BUNDLE}:/bundle" "${IMAGE}" sh -eu -c '
    export HF_HOME=/bundle/hf-cache
    /bundle/venv312/bin/docling-tools models download -o /bundle/models \
        layout tableformer code_formula picture_classifier
    /bundle/venv312/bin/docling-tools models download -o /bundle/models rapidocr
'

echo "==> bundle ready: ${BUNDLE}"
du -sh "${BUNDLE}/venv312" "${BUNDLE}/models"
cat <<EOF

Next: mount it read-only (docker-compose.yml already does, at the same path)
and run the ratification ceremony in deploy/docling-mcp/README.md.
EOF
