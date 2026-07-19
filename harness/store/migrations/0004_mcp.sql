CREATE TABLE mcp_servers (
    server_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    transport TEXT NOT NULL CHECK (transport IN ('http', 'stdio')),
    url TEXT,
    command TEXT,
    args TEXT NOT NULL DEFAULT '[]',
    env TEXT NOT NULL DEFAULT '{}',
    credential_ref TEXT,
    purpose TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE mcp_tool_policies (
    server_id TEXT NOT NULL REFERENCES mcp_servers(server_id),
    tool_name TEXT NOT NULL,
    confirmation_policy TEXT,
    receipt_class TEXT,
    verify_tool TEXT,
    verify_key_param TEXT,
    timeout_s REAL,
    output_limit_bytes INTEGER,
    data_categories TEXT,
    acked_snapshot_sha256 TEXT,
    PRIMARY KEY (server_id, tool_name)
);

CREATE TABLE mcp_tool_snapshots (
    server_id TEXT NOT NULL REFERENCES mcp_servers(server_id),
    tool_name TEXT NOT NULL,
    snapshot_sha256 TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    PRIMARY KEY (server_id, tool_name)
);
