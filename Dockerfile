FROM python:3.12-slim

# bubblewrap contains every model-authored command (BUILD_SPEC_PHASE13 §6.4);
# git takes the per-task snapshot the operator reviews (§6.5). Both are
# load-bearing for a security property rather than conveniences: without bwrap
# `run_command` does not register at all, and without a snapshot a project task
# refuses to start.
RUN apt-get update \
 && apt-get install -y --no-install-recommends bubblewrap git \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml requirements.lock ./
COPY harness ./harness

# Operator-built MCP stdio servers. Baked into the image so mcp_servers rows
# can reference stable absolute paths under /app/servers; each server's own
# source header and tests pin its narrower capability and audit boundary.
COPY servers ./servers

# Pinned, hash-verified dependencies first. pyproject.toml carries open ranges,
# so an unpinned build re-resolved fastapi/httpx/pydantic/mcp on every rebuild —
# and rebuilding is part of deploying any change. The deployed stack is now
# exactly the one the tests ran against; regenerate with
#   uv export --no-dev --no-emit-project -o requirements.lock
# whenever uv.lock changes.
RUN pip install --no-cache-dir -r requirements.lock

# Editable install: keeps harness/store/migrations/*.sql resolvable via
# Path(__file__)-relative lookups, which a built wheel would drop since
# pyproject.toml declares no package-data for non-package files. --no-deps
# because the locked set above is complete and must not be re-resolved.
RUN pip install --no-cache-dir --no-deps -e .

# Runtime state (harness.db, ~/harness-workspace) lives here, separate from
# the source tree, and is backed by the nous_data volume in compose.
RUN mkdir -p /data
WORKDIR /data
ENV HOME=/data \
    LANGSMITH_TRACING=false \
    LANGCHAIN_TRACING_V2=false

EXPOSE 8321

# Safe default: loopback only, reachable from the Docker host alone. The
# peter-sys deployment overrides this in docker-compose.yml to bind that
# host's Tailscale address so the MacBook shell can reach the API; the
# override must stay in step with config.toml's [server].host.
CMD ["uvicorn", "harness.api.app:app", "--host", "127.0.0.1", "--port", "8321"]
