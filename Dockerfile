FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml ./
COPY harness ./harness

# Operator-built MCP stdio servers. Baked into the image so mcp_servers rows
# can reference stable absolute paths under /app/servers; each server's own
# source header and tests pin its narrower capability and audit boundary.
COPY servers ./servers

# Editable install: keeps harness/store/migrations/*.sql resolvable via
# Path(__file__)-relative lookups, which a built wheel would drop since
# pyproject.toml declares no package-data for non-package files.
RUN pip install --no-cache-dir -e .

# Runtime state (harness.db, ~/harness-workspace) lives here, separate from
# the source tree, and is backed by the nous_data volume in compose.
RUN mkdir -p /data
WORKDIR /data
ENV HOME=/data

EXPOSE 8321

# Safe default: loopback only, reachable from the Docker host alone. The
# peter-sys deployment overrides this in docker-compose.yml to bind that
# host's Tailscale address so the MacBook shell can reach the API; the
# override must stay in step with config.toml's [server].host.
CMD ["uvicorn", "harness.api.app:app", "--host", "127.0.0.1", "--port", "8321"]
