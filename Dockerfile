FROM python:3.12-slim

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
ENV HOME=/data

EXPOSE 8321

# Binds 127.0.0.1:8321, matching config.toml's [server].host — with
# network_mode: host in compose this is reachable only from the Docker host,
# same as running uvicorn directly on the host.
CMD ["uvicorn", "harness.api.app:app", "--host", "127.0.0.1", "--port", "8321"]
