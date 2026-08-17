"""Persistence and atomic management transactions for MCP servers and policies."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass

from harness.ids import new_id, utc_now
from harness.serialization import canonical_json as _canonical
from harness.store import events
from harness.store import grants as grant_store
from harness.store.db import Database, transaction

_SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_TOOL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
InjectionHook = Callable[[sqlite3.Connection], None]


class MCPServerNotFound(LookupError):  # noqa: N818
    pass


@dataclass(frozen=True, slots=True)
class MCPServer:
    server_id: str
    name: str
    transport: str
    url: str | None
    command: str | None
    args: list[str]
    env: dict[str, str]
    credential_ref: str | None
    purpose: str
    enabled: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class MCPToolPolicy:
    server_id: str
    tool_name: str
    confirmation_policy: str | None
    receipt_class: str | None
    verify_tool: str | None
    verify_key_param: str | None
    timeout_s: float | None
    output_limit_bytes: int | None
    data_categories: list[str] | None
    acked_snapshot_sha256: str | None
    parallel_safe: bool
    external_read_only: bool


@dataclass(frozen=True, slots=True)
class MCPToolSnapshot:
    server_id: str
    tool_name: str
    snapshot_sha256: str
    first_seen_at: str
    last_seen_at: str


def _server(row: sqlite3.Row) -> MCPServer:
    return MCPServer(
        server_id=row["server_id"],
        name=row["name"],
        transport=row["transport"],
        url=row["url"],
        command=row["command"],
        args=json.loads(row["args"]),
        env=json.loads(row["env"]),
        credential_ref=row["credential_ref"],
        purpose=row["purpose"],
        enabled=bool(row["enabled"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _policy(row: sqlite3.Row) -> MCPToolPolicy:
    return MCPToolPolicy(
        server_id=row["server_id"],
        tool_name=row["tool_name"],
        confirmation_policy=row["confirmation_policy"],
        receipt_class=row["receipt_class"],
        verify_tool=row["verify_tool"],
        verify_key_param=row["verify_key_param"],
        timeout_s=row["timeout_s"],
        output_limit_bytes=row["output_limit_bytes"],
        data_categories=(json.loads(row["data_categories"]) if row["data_categories"] else None),
        acked_snapshot_sha256=row["acked_snapshot_sha256"],
        external_read_only=bool(row["external_read_only"]),
        parallel_safe=bool(row["parallel_safe"]),
    )


def _snapshot(row: sqlite3.Row) -> MCPToolSnapshot:
    return MCPToolSnapshot(**dict(row))


def list_servers(database: Database) -> list[MCPServer]:
    with closing(database.connect()) as connection:
        rows = connection.execute("SELECT * FROM mcp_servers ORDER BY name").fetchall()
    return [_server(row) for row in rows]


def enabled_http_hosts(database: Database) -> tuple[str, ...]:
    from urllib.parse import urlsplit

    return tuple(
        sorted(
            {
                str(urlsplit(server.url or "").hostname)
                for server in list_servers(database)
                if server.enabled and server.transport == "http"
            }
        )
    )


def get_server(database: Database, identifier: str) -> MCPServer | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM mcp_servers WHERE server_id = ? OR name = ?", (identifier, identifier)
        ).fetchone()
    return _server(row) if row else None


def add_server(
    database: Database,
    *,
    name: str,
    transport: str,
    purpose: str,
    trace_id: str,
    url: str | None = None,
    command: str | None = None,
    args: list[str] | None = None,
    env: dict[str, str] | None = None,
    credential_ref: str | None = None,
    after_change: InjectionHook | None = None,
) -> MCPServer:
    if not _SERVER_NAME.fullmatch(name):
        raise ValueError("invalid server name")
    if transport not in {"http", "stdio"} or not purpose.strip():
        raise ValueError("invalid server configuration")
    now = utc_now()
    server_id = new_id("mcpsrv")
    with transaction(database) as connection:
        connection.execute(
            "INSERT INTO mcp_servers(server_id, name, transport, url, command, args, env, "
            "credential_ref, purpose, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                server_id,
                name,
                transport,
                url,
                command,
                _canonical(args or []),
                _canonical(env or {}),
                credential_ref,
                purpose.strip(),
                now,
                now,
            ),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="mcp_server_added",
            payload={"name": name, "server_id": server_id, "transport": transport},
        )
        row = connection.execute(
            "SELECT * FROM mcp_servers WHERE server_id = ?", (server_id,)
        ).fetchone()
    return _server(row)


def set_enabled(database: Database, identifier: str, enabled: bool, *, trace_id: str) -> MCPServer:
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM mcp_servers WHERE server_id = ? OR name = ?", (identifier, identifier)
        ).fetchone()
        if row is None:
            raise MCPServerNotFound(identifier)
        connection.execute(
            "UPDATE mcp_servers SET enabled = ?, updated_at = ? WHERE server_id = ?",
            (int(enabled), now, row["server_id"]),
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="mcp_server_enabled" if enabled else "mcp_server_disabled",
            payload={"name": row["name"], "server_id": row["server_id"]},
        )
        if not enabled:
            # Phase 9 §6.6: the standing authority goes down with the server,
            # in the same transaction that took the server down. Re-enabling
            # does not bring it back — reinstatement is an operator act.
            grant_store.suspend_for_server(
                connection,
                server_name=row["name"],
                reason="server_disabled",
                trace_id=trace_id,
            )
        updated = connection.execute(
            "SELECT * FROM mcp_servers WHERE server_id = ?", (row["server_id"],)
        ).fetchone()
    return _server(updated)


def remove_server(
    database: Database,
    identifier: str,
    *,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> MCPServer:
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM mcp_servers WHERE server_id = ? OR name = ?", (identifier, identifier)
        ).fetchone()
        if row is None:
            raise MCPServerNotFound(identifier)
        actions = connection.execute(
            "SELECT action_id, task_id, tool_id FROM actions WHERE status = 'pending' "
            "AND tool_id LIKE ?",
            (f"mcp.{row['name']}.%",),
        ).fetchall()
        receipt = _canonical(
            {"error": "mcp_server_removed", "ok": False, "output": None, "truncated": False}
        )
        for action in actions:
            connection.execute(
                "UPDATE actions SET status = 'failed', receipt = ?, updated_at = ? WHERE action_id = ?",
                (receipt, now, action["action_id"]),
            )
            connection.execute(
                "UPDATE tasks SET status = 'waiting_for_user', pending_action_id = NULL, "
                "result = ?, version = version + 1, updated_at = ? WHERE task_id = ?",
                (
                    "The MCP server was removed while its action was in flight; it will not retry.",
                    now,
                    action["task_id"],
                ),
            )
            events.append(
                connection,
                trace_id=trace_id,
                task_id=action["task_id"],
                event_type="external_ambiguity_routed",
                payload={"action_id": action["action_id"], "tool_id": action["tool_id"]},
            )
        connection.execute(
            "DELETE FROM mcp_tool_snapshots WHERE server_id = ?", (row["server_id"],)
        )
        connection.execute("DELETE FROM mcp_tool_policies WHERE server_id = ?", (row["server_id"],))
        connection.execute("DELETE FROM mcp_servers WHERE server_id = ?", (row["server_id"],))
        grant_store.suspend_for_server(
            connection, server_name=row["name"], reason="server_disabled", trace_id=trace_id
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="mcp_server_removed",
            payload={
                "failed_actions": len(actions),
                "name": row["name"],
                "server_id": row["server_id"],
            },
        )
    return _server(row)


def set_policy(
    database: Database,
    server_id: str,
    tool_name: str,
    *,
    trace_id: str,
    confirmation_policy: str | None = None,
    receipt_class: str | None = None,
    verify_tool: str | None = None,
    verify_key_param: str | None = None,
    timeout_s: float | None = None,
    output_limit_bytes: int | None = None,
    data_categories: list[str] | None = None,
    parallel_safe: bool = False,
    external_read_only: bool = False,
) -> MCPToolPolicy:
    if not _TOOL_NAME.fullmatch(tool_name):
        raise ValueError("invalid tool name")
    if confirmation_policy not in {None, "always", "not_required"}:
        raise ValueError("invalid confirmation policy")
    if receipt_class not in {None, "transactional", "verifiable"}:
        raise ValueError("invalid MCP receipt class")
    if receipt_class == "verifiable" and (not verify_tool or not verify_key_param):
        raise ValueError("verifiable policy requires verify tool and key parameter")
    if parallel_safe and confirmation_policy != "not_required":
        # Concurrency and an operator answer are incompatible by construction:
        # a batch commits every member before any executes, so there is no
        # point at which a confirmation could be given for one.
        raise ValueError("parallel_safe requires confirmation_policy not_required")
    with transaction(database) as connection:
        connection.execute(
            "INSERT INTO mcp_tool_policies(server_id, tool_name, confirmation_policy, receipt_class, "
            "verify_tool, verify_key_param, timeout_s, output_limit_bytes, data_categories, "
            "parallel_safe, external_read_only) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(server_id, tool_name) DO UPDATE SET "
            "confirmation_policy=excluded.confirmation_policy, receipt_class=excluded.receipt_class, "
            "verify_tool=excluded.verify_tool, verify_key_param=excluded.verify_key_param, "
            "timeout_s=excluded.timeout_s, output_limit_bytes=excluded.output_limit_bytes, "
            "data_categories=excluded.data_categories, parallel_safe=excluded.parallel_safe, "
            "external_read_only=excluded.external_read_only",
            (
                server_id,
                tool_name,
                confirmation_policy,
                receipt_class,
                verify_tool,
                verify_key_param,
                timeout_s,
                output_limit_bytes,
                _canonical(data_categories) if data_categories is not None else None,
                int(parallel_safe),
                int(external_read_only),
            ),
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="mcp_policy_set",
            payload={"server_id": server_id, "tool_name": tool_name},
        )
        row = connection.execute(
            "SELECT * FROM mcp_tool_policies WHERE server_id = ? AND tool_name = ?",
            (server_id, tool_name),
        ).fetchone()
    return _policy(row)


def get_policy(database: Database, server_id: str, tool_name: str) -> MCPToolPolicy | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM mcp_tool_policies WHERE server_id = ? AND tool_name = ?",
            (server_id, tool_name),
        ).fetchone()
    return _policy(row) if row else None


def list_policies(database: Database, server_id: str) -> list[MCPToolPolicy]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM mcp_tool_policies WHERE server_id = ? ORDER BY tool_name", (server_id,)
        ).fetchall()
    return [_policy(row) for row in rows]


def upsert_snapshot(
    database: Database,
    server_id: str,
    tool_name: str,
    snapshot_sha256: str,
    *,
    trace_id: str,
) -> MCPToolSnapshot:
    now = utc_now()
    with transaction(database) as connection:
        connection.execute(
            "INSERT INTO mcp_tool_snapshots(server_id, tool_name, snapshot_sha256, first_seen_at, last_seen_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(server_id, tool_name) DO UPDATE SET "
            "snapshot_sha256=excluded.snapshot_sha256, last_seen_at=excluded.last_seen_at",
            (server_id, tool_name, snapshot_sha256, now, now),
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="mcp_tools_registered",
            payload={"count": 1, "server_id": server_id},
        )
        row = connection.execute(
            "SELECT * FROM mcp_tool_snapshots WHERE server_id = ? AND tool_name = ?",
            (server_id, tool_name),
        ).fetchone()
    return _snapshot(row)


def get_snapshot(database: Database, server_id: str, tool_name: str) -> MCPToolSnapshot | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM mcp_tool_snapshots WHERE server_id = ? AND tool_name = ?",
            (server_id, tool_name),
        ).fetchone()
    return _snapshot(row) if row else None


def ack_snapshot(
    database: Database, server_id: str, tool_name: str, *, trace_id: str
) -> MCPToolPolicy:
    snapshot = get_snapshot(database, server_id, tool_name)
    if snapshot is None:
        raise LookupError("snapshot not found")
    prior = get_policy(database, server_id, tool_name)
    if prior is None:
        prior = set_policy(database, server_id, tool_name, trace_id=trace_id)
    with transaction(database) as connection:
        connection.execute(
            "UPDATE mcp_tool_policies SET acked_snapshot_sha256 = ? WHERE server_id = ? AND tool_name = ?",
            (snapshot.snapshot_sha256, server_id, tool_name),
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="mcp_policy_set",
            payload={
                "acked_snapshot_sha256": snapshot.snapshot_sha256,
                "server_id": server_id,
                "tool_name": tool_name,
            },
        )
        row = connection.execute(
            "SELECT * FROM mcp_tool_policies WHERE server_id = ? AND tool_name = ?",
            (server_id, tool_name),
        ).fetchone()
    return _policy(row)


def apply_discovery(
    database: Database,
    server_id: str,
    snapshots: dict[str, str],
    *,
    trace_id: str,
    swap_registry: Callable[[], None],
) -> None:
    """Commit snapshot/drift state around one all-or-nothing registry swap."""
    now = utc_now()
    with transaction(database) as connection:
        prior_rows = connection.execute(
            "SELECT tool_name, snapshot_sha256 FROM mcp_tool_snapshots WHERE server_id = ?",
            (server_id,),
        ).fetchall()
        prior = {row["tool_name"]: row["snapshot_sha256"] for row in prior_rows}
        for tool_name, snapshot_sha256 in snapshots.items():
            previous = prior.get(tool_name)
            if previous is not None and previous != snapshot_sha256:
                events.append(
                    connection,
                    trace_id=trace_id,
                    event_type="mcp_drift_detected",
                    payload={
                        "new_snapshot_sha256": snapshot_sha256,
                        "old_snapshot_sha256": previous,
                        "server_id": server_id,
                        "tool_name": tool_name,
                    },
                )
                # Phase 9 §6.6 extends Phase 5 §6.6: drift already reverts the
                # policy, and now also forfeits any standing grant on the tool.
                # This fires whether or not a policy override existed — the
                # grant was earned against a tool that no longer presents the
                # same contract, which is exactly the trust that has lapsed.
                server_row = connection.execute(
                    "SELECT name FROM mcp_servers WHERE server_id = ?", (server_id,)
                ).fetchone()
                if server_row is not None:
                    grant_store.suspend_for_tool(
                        connection,
                        tool_id=f"mcp.{server_row['name']}.{tool_name}",
                        reason="mcp_drift",
                        trace_id=trace_id,
                    )
                policy = connection.execute(
                    "SELECT * FROM mcp_tool_policies WHERE server_id = ? AND tool_name = ?",
                    (server_id, tool_name),
                ).fetchone()
                if policy is not None and (
                    any(
                        policy[field] is not None
                        for field in (
                            "confirmation_policy",
                            "receipt_class",
                            "verify_tool",
                            "verify_key_param",
                            "timeout_s",
                            "output_limit_bytes",
                            "data_categories",
                        )
                    )
                    # A read-only declaration is a relaxation like any other and
                    # is made against a shape the operator read. It is stored as
                    # 0/1 rather than NULL, so the emptiness test above cannot
                    # see it, and without this a drifted tool would keep the one
                    # grant that exempts it from the mutation gate.
                    or policy["external_read_only"]
                ):
                    connection.execute(
                        "UPDATE mcp_tool_policies SET confirmation_policy=NULL, receipt_class=NULL, "
                        "verify_tool=NULL, verify_key_param=NULL, timeout_s=NULL, "
                        "output_limit_bytes=NULL, data_categories=NULL, acked_snapshot_sha256=NULL, "
                        "parallel_safe=0, external_read_only=0 "
                        "WHERE server_id = ? AND tool_name = ?",
                        (server_id, tool_name),
                    )
                    events.append(
                        connection,
                        trace_id=trace_id,
                        event_type="mcp_policy_reverted",
                        payload={"server_id": server_id, "tool_name": tool_name},
                    )
            connection.execute(
                "INSERT INTO mcp_tool_snapshots(server_id, tool_name, snapshot_sha256, first_seen_at, last_seen_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(server_id, tool_name) DO UPDATE SET "
                "snapshot_sha256=excluded.snapshot_sha256, last_seen_at=excluded.last_seen_at",
                (server_id, tool_name, snapshot_sha256, now, now),
            )
        removed = set(prior) - set(snapshots)
        for tool_name in removed:
            connection.execute(
                "DELETE FROM mcp_tool_snapshots WHERE server_id = ? AND tool_name = ?",
                (server_id, tool_name),
            )
        swap_registry()
        events.append(
            connection,
            trace_id=trace_id,
            event_type="mcp_tools_changed" if prior else "mcp_tools_registered",
            payload={"count": len(snapshots), "server_id": server_id},
        )
