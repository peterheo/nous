FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml ./
COPY harness ./harness

# Operator-built MCP servers (read-only stdio; see servers/nous_status.py).
# Baked into the image so mcp_servers rows can reference stable absolute
# paths like /app/servers/nous_status.py.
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

# Binds 127.0.0.1:8321, matching config.toml's [server].host — with
# network_mode: host in compose this is reachable only from the Docker host,
# same as running uvicorn directly on the host.
CMD ["uvicorn", "harness.api.app:app", "--host", "127.0.0.1", "--port", "8321"]
