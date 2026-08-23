"""Action persistence: dispatch, settlement, and confirmation of tool calls."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from harness.ids import new_id, utc_now
from harness.serialization import canonical_json
from harness.store import events, graph_checkpoints, jobs
from harness.store.db import Database, transaction
from harness.store.task_rows import (
    IllegalTransition,
    Json,
    StandingGrantPath,
    Task,
    TaskNotFound,
    _abandons_in_flight_tool,
    _apply_transition,
    _settle_pending_action_on_exit,
    _task,
    content_hash,
    get,
    record_strike,
    transition,
)


class ActionNotFound(LookupError):  # noqa: N818
    pass


@dataclass(frozen=True, slots=True)
class Action:
    action_id: str
    task_id: str
    step_id: str
    tool_id: str
    arguments: Json
    arguments_hash: str
    idempotency_key: str
    intent_hash: str | None
    prior_state: Json | None
    status: str
    receipt: Json | None
    requires_confirmation: bool
    confirmed_at: str | None
    disclosure_hash: str | None
    created_at: str
    updated_at: str
    batch_id: str | None
    batch_seq: int | None


@dataclass(frozen=True, slots=True)
class ExternalCall:
    call_id: str
    action_id: str
    tool_id: str
    provider: str
    host: str
    data_categories: list[str]
    opt_in_source: str
    created_at: str


def arguments_hash(arguments: Json) -> str:
    return content_hash(canonical_json(arguments))


def _action(row: sqlite3.Row) -> Action:
    return Action(
        action_id=row["action_id"],
        task_id=row["task_id"],
        step_id=row["step_id"],
        tool_id=row["tool_id"],
        arguments=json.loads(row["arguments"]),
        arguments_hash=row["arguments_hash"],
        idempotency_key=row["idempotency_key"],
        intent_hash=row["intent_hash"],
        prior_state=json.loads(row["prior_state"]) if row["prior_state"] else None,
        status=row["status"],
        receipt=json.loads(row["receipt"]) if row["receipt"] else None,
        requires_confirmation=bool(row["requires_confirmation"]),
        confirmed_at=row["confirmed_at"],
        disclosure_hash=row["disclosure_hash"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        batch_id=row["batch_id"],
        batch_seq=row["batch_seq"],
    )


def _external_call(row: sqlite3.Row) -> ExternalCall:
    return ExternalCall(
        call_id=row["call_id"],
        action_id=row["action_id"],
        tool_id=row["tool_id"],
        provider=row["provider"],
        host=row["host"],
        data_categories=json.loads(row["data_categories"]),
        opt_in_source=row["opt_in_source"],
        created_at=row["created_at"],
    )


def get_action(database: Database, action_id: str) -> Action:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM actions WHERE action_id = ?", (action_id,)
        ).fetchone()
    if row is None:
        raise ActionNotFound(action_id)
    return _action(row)


def list_actions(database: Database, task_id: str) -> list[Action]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM actions WHERE task_id = ? ORDER BY created_at, rowid", (task_id,)
        ).fetchall()
    return [_action(row) for row in rows]


def recent_tool_receipts(database: Database, tool_id: str, *, limit: int = 3) -> list[Json]:
    """The newest successful receipts this tool has produced, across all tasks.

    Read to tell the planner what shape a tool's output actually has. Scoped to
    `completed` because a failed call's envelope describes the failure, not the
    tool. Ordered newest-first so a tool whose payload changed offers its
    current shape before its old one.
    """
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT receipt FROM actions WHERE tool_id = ? AND status = 'completed' "
            "AND receipt IS NOT NULL ORDER BY updated_at DESC, rowid DESC LIMIT ?",
            (tool_id, limit),
        ).fetchall()
    receipts: list[Json] = []
    for row in rows:
        try:
            receipts.append(json.loads(row["receipt"]))
        except (TypeError, json.JSONDecodeError):
            continue
    return receipts


def step_tool_dispatches(database: Database, task_id: str, step_id: str) -> dict[str, int]:
    """How many times each tool was *decided on* for this step, by tool id.

    Counts dispatch decisions, not actions: a `call_tools` batch shares one
    `batch_id` and is one decision however wide it is. Counting actions instead
    would make a legitimate two-batch fan-out — six fetches of six different
    pages — indistinguishable from a model re-deciding to search six times,
    which is the whole thing being measured.

    Derived from durable rows rather than a counter, so a crash mid-step
    re-derives it exactly and there is nothing to reconcile.
    """
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT tool_id, COUNT(DISTINCT COALESCE(batch_id, action_id)) AS dispatches "
            "FROM actions WHERE task_id = ? AND step_id = ? GROUP BY tool_id",
            (task_id, step_id),
        ).fetchall()
    return {row["tool_id"]: int(row["dispatches"]) for row in rows}


def identical_observation_run(actions: list[Action]) -> int:
    """Return the trailing run length of identical durable receipts."""
    with_receipts = [action for action in actions if action.receipt is not None]
    if not with_receipts:
        return 0
    latest = with_receipts[-1].receipt
    repeat = 0
    for action in reversed(with_receipts):
        if action.receipt != latest:
            break
        repeat += 1
    return repeat


def list_external_calls(database: Database, task_id: str) -> list[ExternalCall]:
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT external_calls.* FROM external_calls JOIN actions USING(action_id) "
            "WHERE actions.task_id = ? ORDER BY external_calls.created_at, external_calls.rowid",
            (task_id,),
        ).fetchall()
    return [_external_call(row) for row in rows]


def get_external_call(database: Database, action_id: str) -> ExternalCall | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM external_calls WHERE action_id = ?", (action_id,)
        ).fetchone()
    return _external_call(row) if row else None


def action_attempt(database: Database, task_id: str, step_id: str) -> int:
    with closing(database.connect()) as connection:
        return int(
            connection.execute(
                "SELECT COUNT(*) + 1 FROM actions WHERE task_id = ? AND step_id = ?",
                (task_id, step_id),
            ).fetchone()[0]
        )


def tool_action_count(database: Database, task_id: str, tool_id: str) -> int:
    """How many actions this task has dispatched for one tool.

    Task state, not session history. Phase 13 §6.4.3 bounds commands per task,
    and the distinction is the one the chat origination cap got wrong: a bound
    that counts everything a session ever did is a lifetime quota wearing a
    concurrency limit's name. A task is finite by construction — its own
    budgets terminate it — so counting its own rows is the right scope.
    """
    with closing(database.connect()) as connection:
        return int(
            connection.execute(
                "SELECT COUNT(*) FROM actions WHERE task_id = ? AND tool_id = ?",
                (task_id, tool_id),
            ).fetchone()[0]
        )


def _material_disclosure(row: sqlite3.Row | None) -> Json | None:
    """What the operator was actually shown, minus its action-scoped binding.

    `opt_in_source` embeds the action id it authorized, so two disclosures for
    the same call never compare equal verbatim. Everything the confirmation
    prompt puts in front of a person — provider, host, data categories — is
    here, and that is what has to match.
    """
    if row is None:
        return None
    return {
        "tool_id": row["tool_id"],
        "provider": row["provider"],
        "host": row["host"],
        "data_categories": json.loads(row["data_categories"]),
    }


def _inheritable_confirmation(
    connection: sqlite3.Connection,
    *,
    task_id: str,
    step_id: str,
    tool_id: str,
    arg_hash: str,
    disclosure: Json | None,
) -> str | None:
    """The action whose confirmation already covers this dispatch, if any.

    A confirmation authorizes one intent. When the tool call carrying that
    intent *failed*, nothing was spent: no effect landed, so re-running the
    byte-identical call is the approved intent still being attempted, not a
    second one. `task_5c3dc0b5` (2026-07-29) put the same
    `mcp.firecrawl.scrape` in front of the operator twice in thirteen seconds
    for exactly this reason, because a retry mints a fresh action row and the
    gateway admits an action only on its own `confirmed_at`.

    Every clause below is load-bearing, and together they keep this from being
    a standing grant by another name (Phase 9 §9 — a grant is an operator act,
    and eligibility never creates one):

    - **Same task, same step.** Nothing is inherited across tasks or across a
      revision that genuinely restarts the step's work.
    - **Same tool, byte-identical arguments.** No shape, no wildcard, no
      subset. The one call the operator read is the only call covered.
    - **The prior attempt failed.** Success never lends its confirmation: a
      landed effect means the next call is a *second* effect, which is a new
      intent and gets its own prompt. This is what keeps `create_event` from
      writing twice on one approval.
    - **The disclosure still matches materially.** A moved host or a widened
      data category is a different thing to have agreed to.

    `confirmation_policy` is unchanged and every action still carries its own
    `confirmed_at` before the gateway will admit it.
    """
    row = connection.execute(
        "SELECT a.action_id FROM actions a WHERE a.task_id = ? AND a.step_id = ? "
        "AND a.tool_id = ? AND a.arguments_hash = ? AND a.requires_confirmation = 1 "
        "AND a.confirmed_at IS NOT NULL AND a.status = 'failed' "
        "ORDER BY a.created_at DESC, a.rowid DESC",
        (task_id, step_id, tool_id, arg_hash),
    ).fetchone()
    if row is None:
        return None
    prior = connection.execute(
        "SELECT * FROM external_calls WHERE action_id = ?", (row["action_id"],)
    ).fetchone()
    current = dict(disclosure) if disclosure is not None else None
    if current is not None:
        current.pop("opt_in_source", None)
    if _material_disclosure(prior) != current:
        return None
    return str(row["action_id"])


def _record_confirmation_posture(
    connection: sqlite3.Connection,
    *,
    task_row: sqlite3.Row,
    action_id: str,
    step_id: str,
    tool_id: str,
    arg_hash: str,
    disclosure_hash: str | None,
    inherited_from: str | None,
    trace_id: str,
) -> None:
    """Audit how a confirmation-gated action came to be authorized.

    Either the operator is being asked now, or an earlier confirmation of this
    exact call is being reused; the two are distinct event types so the ledger
    can never read an inherited authorization as a fresh human decision.
    """
    task_id = str(task_row["task_id"])
    if inherited_from is not None:
        events.append(
            connection,
            trace_id=trace_id,
            session_id=task_row["session_id"],
            task_id=task_id,
            event_type="confirmation_reused",
            payload={
                "action_id": action_id,
                "arguments_hash": arg_hash,
                "inherited_from": inherited_from,
                "tool_id": tool_id,
            },
        )
        return
    events.append(
        connection,
        trace_id=trace_id,
        session_id=task_row["session_id"],
        task_id=task_id,
        event_type="confirmation_requested",
        payload={
            "action_id": action_id,
            "arguments_hash": arg_hash,
            "disclosure_hash": disclosure_hash,
            "tool_id": tool_id,
        },
    )


def _bind_disclosure(
    disclosure: Json | None, *, action_id: str, grant_id: str | None
) -> tuple[Json | None, str | None]:
    """Bind a pre-network disclosure to the authority that admitted the call.

    An external disclosure that says only "confirmation" names no particular
    confirmation. Binding it to the action id — or, on the Phase 9 standing
    path, to the grant that stood in for the human — is what makes the row
    auditable after the fact: reading it tells you *which* authority ran this
    call, not merely that some authority did.
    """
    if disclosure is None:
        return None, None
    bound = dict(disclosure)
    if bound.get("opt_in_source") == "confirmation":
        bound["opt_in_source"] = (
            f"standing_grant:{grant_id}" if grant_id is not None else f"confirmation:{action_id}"
        )
    return bound, content_hash(canonical_json(bound))


@dataclass(frozen=True, slots=True)
class _ActionRequest:
    """One admitted call, as the dispatch contract needs to see it."""

    tool_id: str
    arguments: Json
    idempotency_key: str
    external_disclosure: Json | None = None
    intent_hash: str | None = None
    prior_state: Json | None = None
    requires_confirmation: bool = False


def _record_external_call(
    connection: sqlite3.Connection,
    *,
    task_row: sqlite3.Row,
    task_id: str,
    action_id: str,
    tool_id: str,
    disclosure: Json,
    now: str,
    trace_id: str,
) -> None:
    """Persist the pre-network disclosure and its audit event."""
    if disclosure.get("tool_id") != tool_id:
        raise ValueError("external disclosure tool mismatch")
    call_id = new_id("call")
    connection.execute(
        "INSERT INTO external_calls(call_id, action_id, tool_id, provider, host, "
        "data_categories, opt_in_source, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            call_id,
            action_id,
            tool_id,
            disclosure["provider"],
            disclosure["host"],
            canonical_json(disclosure["data_categories"]),
            disclosure["opt_in_source"],
            now,
        ),
    )
    events.append(
        connection,
        trace_id=trace_id,
        session_id=task_row["session_id"],
        task_id=task_id,
        event_type="external_call_recorded",
        payload={
            "action_id": action_id,
            "call_id": call_id,
            "host": disclosure["host"],
            "tool_id": tool_id,
        },
    )


def _dispatch_replay(
    connection: sqlite3.Connection,
    *,
    requests: list[_ActionRequest],
    task_id: str,
    step_id: str,
) -> list[Action] | None:
    """Return the original actions for a replayed dispatch, or None if new.

    An idempotency key names one action forever, so a replay returns rows
    rather than dispatching again. A batch replays whole or not at all: a
    partial match means one commit wrote some members and not others, which
    the dispatch transaction makes impossible and so must never be papered
    over by dispatching the remainder.
    """
    rows = [
        connection.execute(
            "SELECT * FROM actions WHERE idempotency_key = ?", (request.idempotency_key,)
        ).fetchone()
        for request in requests
    ]
    found = [row for row in rows if row is not None]
    if not found:
        return None
    if len(requests) == 1:
        return [_action(found[0])]
    if len(found) != len(requests):
        raise IllegalTransition("partial parallel action replay")
    batch_ids = {row["batch_id"] for row in found}
    matches = (
        len(batch_ids) == 1
        and None not in batch_ids
        and all(row["task_id"] == task_id and row["step_id"] == step_id for row in found)
        and [row["batch_seq"] for row in found] == list(range(len(found)))
    )
    if not matches:
        raise IllegalTransition("parallel action replay mismatch")
    return [_action(row) for row in found]


@dataclass(frozen=True, slots=True)
class _Authority:
    """What a width-one dispatch may carry beyond the call itself."""

    prior_state: Json | None
    requires_confirmation: bool
    grant_id: str | None
    inherited_from: str | None
    disclosure: Json | None
    disclosure_hash: str | None


def _resolve_authority(
    connection: sqlite3.Connection,
    *,
    request: _ActionRequest,
    action_id: str,
    task_id: str,
    step_id: str,
    task_row: sqlite3.Row,
    trace_id: str,
    prior_state_loader: Callable[[], tuple[Json, bool]] | None,
    standing_grant: StandingGrantPath | None,
) -> _Authority:
    """Settle confirmation, the standing path, and disclosure binding.

    Only a width-one dispatch reaches here: confirmation binds one operator
    answer to one set of arguments, and a standing grant removes exactly that
    confirmation for exactly that pair.
    """
    prior_state = request.prior_state
    requires_confirmation = request.requires_confirmation
    if prior_state_loader is not None:
        # Filesystem capture occurs while this immediate transaction is open,
        # so the action row, confirmation decision, prior content, and
        # pending-action pointer commit or roll back together.
        prior_state, requires_confirmation = prior_state_loader()
    grant_id = (
        standing_grant.resolve(
            connection,
            tool_id=request.tool_id,
            arguments=request.arguments,
            task_id=task_id,
            session_id=task_row["session_id"],
            trace_id=trace_id,
        )
        if requires_confirmation and standing_grant is not None
        else None
    )
    requires_confirmation = requires_confirmation and grant_id is None
    disclosure, disclosure_hash = _bind_disclosure(
        request.external_disclosure, action_id=action_id, grant_id=grant_id
    )
    inherited_from = (
        _inheritable_confirmation(
            connection,
            task_id=task_id,
            step_id=step_id,
            tool_id=request.tool_id,
            arg_hash=arguments_hash(request.arguments),
            disclosure=disclosure,
        )
        if requires_confirmation
        else None
    )
    return _Authority(
        prior_state=prior_state,
        requires_confirmation=requires_confirmation,
        grant_id=grant_id,
        inherited_from=inherited_from,
        disclosure=disclosure,
        disclosure_hash=disclosure_hash,
    )


def _insert_action_row(
    connection: sqlite3.Connection,
    *,
    action_id: str,
    task_id: str,
    step_id: str,
    request: _ActionRequest,
    arg_hash: str,
    authority: _Authority | None,
    disclosure_hash: str | None,
    now: str,
    batch_id: str | None,
    sequence: int | None,
) -> None:
    """Insert one action row. ``authority`` is None for a batch member."""
    connection.execute(
        "INSERT INTO actions(action_id, task_id, step_id, tool_id, arguments, "
        "arguments_hash, idempotency_key, intent_hash, prior_state, "
        "requires_confirmation, disclosure_hash, confirmed_at, created_at, updated_at, "
        "batch_id, batch_seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            action_id,
            task_id,
            step_id,
            request.tool_id,
            canonical_json(request.arguments),
            arg_hash,
            request.idempotency_key,
            request.intent_hash if authority is not None else None,
            canonical_json(authority.prior_state)
            if authority is not None and authority.prior_state is not None
            else None,
            int(authority.requires_confirmation) if authority is not None else 0,
            disclosure_hash,
            now if authority is not None and authority.inherited_from is not None else None,
            now,
            now,
            batch_id,
            sequence,
        ),
    )


def _write_dispatch_member(
    connection: sqlite3.Connection,
    *,
    action_id: str,
    task_id: str,
    step_id: str,
    task_row: sqlite3.Row,
    request: _ActionRequest,
    authority: _Authority | None,
    disclosure: tuple[Json | None, str | None],
    now: str,
    trace_id: str,
    batch_id: str | None,
    sequence: int | None,
    standing_grant: StandingGrantPath | None,
) -> None:
    """Write one member of a dispatch: its row, grant usage, disclosure, event."""
    bound, disclosure_hash = disclosure
    arg_hash = arguments_hash(request.arguments)
    _insert_action_row(
        connection,
        action_id=action_id,
        task_id=task_id,
        step_id=step_id,
        request=request,
        arg_hash=arg_hash,
        authority=authority,
        disclosure_hash=disclosure_hash,
        now=now,
        batch_id=batch_id,
        sequence=sequence,
    )
    if authority is not None and authority.grant_id is not None:
        assert standing_grant is not None
        standing_grant.record(
            connection,
            grant_id=authority.grant_id,
            action_id=action_id,
            tool_id=request.tool_id,
            task_id=task_id,
            session_id=task_row["session_id"],
            trace_id=trace_id,
        )
    if bound is not None:
        _record_external_call(
            connection,
            task_row=task_row,
            task_id=task_id,
            action_id=action_id,
            tool_id=request.tool_id,
            disclosure=bound,
            now=now,
            trace_id=trace_id,
        )
    payload = {"action_id": action_id, "arguments_hash": arg_hash, "tool_id": request.tool_id}
    if sequence is not None:
        payload |= {"batch_id": batch_id, "batch_seq": sequence}
    events.append(
        connection,
        trace_id=trace_id,
        session_id=task_row["session_id"],
        task_id=task_id,
        event_type="action_dispatched",
        payload=payload,
    )


def _dispatch_preconditions(
    connection: sqlite3.Connection, task_id: str, step_id: str, width: int
) -> tuple[sqlite3.Row, Json]:
    """Everything true before an action row may be written, and the spend it costs.

    All three of `actions`' foreign keys and both budget rules refuse here, as
    domain errors. `step_id` used to be the exception: it was left to SQLite
    and surfaced as a raw `IntegrityError` that no caller catches, while
    `create` had already been raising "unknown session" and "unknown or
    disabled project" for its own two.
    """
    task_row = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    if task_row is None:
        raise TaskNotFound(task_id)
    step = connection.execute("SELECT 1 FROM plan_steps WHERE step_id = ?", (step_id,)).fetchone()
    if step is None:
        raise ValueError("unknown step")
    if task_row["status"] != "running" or task_row["pending_action_id"] is not None:
        raise IllegalTransition("task cannot dispatch an action")
    spent = json.loads(task_row["spent"])
    next_tool_calls = int(spent.get("tool_calls", 0)) + width
    if next_tool_calls > int(json.loads(task_row["budgets"])["max_tool_calls"]):
        raise IllegalTransition("action dispatch exceeds tool-call budget")
    spent["tool_calls"] = next_tool_calls
    return task_row, spent


def _dispatch(
    database: Database,
    *,
    task_id: str,
    step_id: str,
    requests: list[_ActionRequest],
    trace_id: str,
    prior_state_loader: Callable[[], tuple[Json, bool]] | None = None,
    standing_grant: StandingGrantPath | None = None,
) -> list[Action]:
    """The §5.1 action-dispatch contract, at any width from one to four.

    One transaction writes every action row, every external disclosure, the
    confirmation posture, the spent counters, the pending-action pointer, and
    the audit events — committed before any handler runs. Width is the only
    thing that varies, and it varies in what a dispatch may *carry*, not in
    how it settles: confirmation authority, a write's prior-state capture, and
    the standing-grant path bind one operator answer to one set of arguments,
    so they are available only at width one. A batch dispatches every member
    before any executes, which is precisely the point at which no operator
    could have answered for a member.
    """
    width = len(requests)
    if not 1 <= width <= 4:
        raise ValueError("a dispatch must carry one to four calls")
    if len({request.idempotency_key for request in requests}) != width:
        raise ValueError("a dispatch must not repeat an idempotency key")
    parallel = width > 1
    now = utc_now()
    batch_id = new_id("batch") if parallel else None
    action_ids = [new_id("action") for _ in requests]
    with transaction(database) as connection:
        replay = _dispatch_replay(connection, requests=requests, task_id=task_id, step_id=step_id)
        if replay is not None:
            return replay
        task_row, spent = _dispatch_preconditions(connection, task_id, step_id, width)

        authority = (
            None
            if parallel
            else _resolve_authority(
                connection,
                request=requests[0],
                action_id=action_ids[0],
                task_id=task_id,
                step_id=step_id,
                task_row=task_row,
                trace_id=trace_id,
                prior_state_loader=prior_state_loader,
                standing_grant=standing_grant,
            )
        )
        disclosures = (
            [_validated_parallel_disclosure(member) for member in requests]
            if parallel
            else [(authority.disclosure, authority.disclosure_hash)]  # type: ignore[union-attr]
        )
        awaits_operator = authority is not None and (
            authority.requires_confirmation and authority.inherited_from is None
        )
        next_status = "waiting_for_user" if awaits_operator else "waiting_for_tool"

        for sequence, (action_id, member) in enumerate(zip(action_ids, requests, strict=True)):
            _write_dispatch_member(
                connection,
                action_id=action_id,
                task_id=task_id,
                step_id=step_id,
                task_row=task_row,
                request=member,
                authority=authority,
                disclosure=disclosures[sequence],
                now=now,
                trace_id=trace_id,
                batch_id=batch_id,
                sequence=sequence if parallel else None,
                standing_grant=standing_grant,
            )

        connection.execute(
            "UPDATE tasks SET pending_action_id = ?, status = ?, spent = ?, "
            "version = version + 1, updated_at = ? WHERE task_id = ?",
            (action_ids[0], next_status, canonical_json(spent), now, task_id),
        )
        if parallel:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=task_row["session_id"],
                task_id=task_id,
                event_type="parallel_actions_dispatched",
                payload={
                    "action_ids": action_ids,
                    "batch_id": batch_id,
                    "tool_ids": [member.tool_id for member in requests],
                },
            )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=task_row["session_id"],
            task_id=task_id,
            event_type="task_transition",
            payload={"from": "running", "to": next_status},
        )
        if authority is not None and authority.requires_confirmation:
            _record_confirmation_posture(
                connection,
                task_row=task_row,
                action_id=action_ids[0],
                step_id=step_id,
                tool_id=requests[0].tool_id,
                arg_hash=arguments_hash(requests[0].arguments),
                disclosure_hash=authority.disclosure_hash,
                inherited_from=authority.inherited_from,
                trace_id=trace_id,
            )
        rows = (
            connection.execute(
                "SELECT * FROM actions WHERE batch_id = ? ORDER BY batch_seq", (batch_id,)
            ).fetchall()
            if parallel
            else connection.execute(
                "SELECT * FROM actions WHERE action_id = ?", (action_ids[0],)
            ).fetchall()
        )
    return [_action(row) for row in rows]


def dispatch_action(
    database: Database,
    *,
    task_id: str,
    step_id: str,
    tool_id: str,
    arguments: Json,
    idempotency_key: str,
    trace_id: str,
    intent_hash: str | None = None,
    prior_state: Json | None = None,
    requires_confirmation: bool = False,
    prior_state_loader: Callable[[], tuple[Json, bool]] | None = None,
    external_disclosure: Json | None = None,
    standing_grant: StandingGrantPath | None = None,
) -> Action:
    """Dispatch one admitted call — `_dispatch` at width one."""
    return _dispatch(
        database,
        task_id=task_id,
        step_id=step_id,
        requests=[
            _ActionRequest(
                tool_id=tool_id,
                arguments=arguments,
                idempotency_key=idempotency_key,
                external_disclosure=external_disclosure,
                intent_hash=intent_hash,
                prior_state=prior_state,
                requires_confirmation=requires_confirmation,
            )
        ],
        trace_id=trace_id,
        prior_state_loader=prior_state_loader,
        standing_grant=standing_grant,
    )[0]


def _validated_action_calls(calls: list[Json]) -> list[_ActionRequest]:
    """Validate the declared call shape and return it as dispatch requests.

    ``requires_confirmation`` is optional and legal only at width one. A batch
    commits every member before any executes, so there is no point at which an
    operator could have answered for one — the restriction belongs to width,
    not to the batch shape, which is why a width-one batch keeps the gate.
    """
    if not 1 <= len(calls) <= 4:
        raise ValueError("an action batch must contain one to four calls")
    required = {"tool_id", "arguments", "idempotency_key", "external_disclosure"}
    optional = required | {"requires_confirmation"}
    if any(not isinstance(call, dict) or not required <= set(call) <= optional for call in calls):
        raise ValueError("invalid parallel action call")
    keys = [call["idempotency_key"] for call in calls]
    valid = (
        all(isinstance(key, str) and key for key in keys)
        and len(set(keys)) == len(keys)
        and all(isinstance(call["tool_id"], str) for call in calls)
        and all(isinstance(call["arguments"], dict) for call in calls)
        and all(isinstance(call.get("requires_confirmation", False), bool) for call in calls)
    )
    if not valid:
        raise ValueError("invalid parallel action call")
    if len(calls) > 1 and any(call.get("requires_confirmation") for call in calls):
        raise ValueError("parallel actions cannot require confirmation")
    return [
        _ActionRequest(
            tool_id=call["tool_id"],
            arguments=call["arguments"],
            idempotency_key=call["idempotency_key"],
            external_disclosure=call["external_disclosure"],
            requires_confirmation=bool(call.get("requires_confirmation", False)),
        )
        for call in calls
    ]


def _validated_parallel_disclosure(call: _ActionRequest) -> tuple[Json | None, str | None]:
    disclosure = call.external_disclosure
    if disclosure is None:
        return None, None
    if not isinstance(disclosure, dict) or disclosure.get("tool_id") != call.tool_id:
        raise ValueError("external disclosure tool mismatch")
    if disclosure.get("opt_in_source") == "confirmation":
        raise ValueError("parallel actions cannot require confirmation")
    return disclosure, content_hash(canonical_json(disclosure))


def dispatch_action_batch(
    database: Database,
    *,
    task_id: str,
    step_id: str,
    calls: list[Json],
    trace_id: str,
) -> list[Action]:
    """Dispatch one to four pre-admitted calls — `_dispatch` over declared calls.

    ``pending_action_id`` remains the compatibility pointer to member zero;
    the batch columns identify every member for finalization and recovery, and
    are left NULL at width one so a lone action stays exactly the row it was.
    """
    return _dispatch(
        database,
        task_id=task_id,
        step_id=step_id,
        requests=_validated_action_calls(calls),
        trace_id=trace_id,
    )


def list_action_batch(database: Database, action_id: str) -> list[Action]:
    """Return the declared-order batch containing ``action_id``, or one action."""
    with closing(database.connect()) as connection:
        member = connection.execute(
            "SELECT * FROM actions WHERE action_id = ?", (action_id,)
        ).fetchone()
        if member is None:
            raise ActionNotFound(action_id)
        if member["batch_id"] is None:
            return [_action(member)]
        rows = connection.execute(
            "SELECT * FROM actions WHERE batch_id = ? ORDER BY batch_seq",
            (member["batch_id"],),
        ).fetchall()
    return [_action(row) for row in rows]


def _validate_action_batch_results(rows: list[sqlite3.Row], results: dict[str, Json]) -> None:
    expected_ids = {row["action_id"] for row in rows}
    if set(results) != expected_ids:
        raise ValueError("parallel action results do not match the batch")
    for action_id, result in results.items():
        valid = (
            isinstance(result, dict)
            and set(result) == {"receipt", "ok"}
            and isinstance(result["receipt"], dict)
            and isinstance(result["ok"], bool)
        )
        if not valid:
            raise ValueError(f"invalid result for parallel action {action_id}")


def _settle_actions(
    connection: sqlite3.Connection,
    *,
    rows: list[sqlite3.Row],
    results: dict[str, Json],
    task_row: sqlite3.Row,
    trace_id: str,
    now: str,
    cancelled: bool,
    distill: frozenset[str],
) -> None:
    """The §5.1 action-completion contract, at any width.

    Every receipt, every spend adjustment, the cleared pending-action pointer,
    the release back to `running`, and the audit events commit together. A
    batch settles in declared `batch_seq` order because that is the order the
    planner was shown; at width one the order is the single row.
    """
    spent = json.loads(task_row["spent"])
    for row in rows:
        result = results[row["action_id"]]
        ok = result["ok"]
        status = "cancelled" if cancelled else ("completed" if ok else "failed")
        receipt = None if cancelled else canonical_json(result["receipt"])
        connection.execute(
            "UPDATE actions SET status = ?, receipt = ?, updated_at = ? WHERE action_id = ?",
            (status, receipt, now, row["action_id"]),
        )
        if not cancelled and ok:
            spent["consecutive_failures"] = 0
        elif not cancelled:
            spent["failures"] = int(spent.get("failures", 0)) + 1
            spent["consecutive_failures"] = int(spent.get("consecutive_failures", 0)) + 1
        payload = {
            "action_id": row["action_id"],
            "status": status,
            "tool_id": row["tool_id"],
        }
        if row["batch_id"] is not None:
            payload |= {"batch_id": row["batch_id"], "batch_seq": row["batch_seq"]}
        completion_event = events.append(
            connection,
            trace_id=trace_id,
            session_id=task_row["session_id"],
            task_id=row["task_id"],
            event_type="action_denied" if cancelled else "action_completed",
            payload=payload,
        )
        if row["action_id"] in distill and ok and not cancelled:
            jobs.enqueue_in_transaction(
                connection,
                kind="distill_action",
                payload={
                    "action_id": row["action_id"],
                    "source_event_id": completion_event.event_id,
                    "session_id": task_row["session_id"],
                    "task_id": row["task_id"],
                    "trace_id": trace_id,
                },
                priority=2,
            )

    task_id = rows[0]["task_id"]
    if cancelled:
        connection.execute(
            "UPDATE tasks SET pending_action_id = NULL, updated_at = ? WHERE task_id = ?",
            (now, task_id),
        )
        return
    connection.execute(
        "UPDATE tasks SET pending_action_id = NULL, status = 'running', spent = ?, "
        "version = version + 1, updated_at = ? WHERE task_id = ?",
        (canonical_json(spent), now, task_id),
    )
    events.append(
        connection,
        trace_id=trace_id,
        session_id=task_row["session_id"],
        task_id=task_id,
        event_type="task_transition",
        payload={"from": task_row["status"], "to": "running"},
    )


def complete_action_batch(
    database: Database,
    batch_id: str,
    *,
    results: dict[str, Json],
    trace_id: str,
) -> list[Action]:
    """Persist every batch receipt and release the task in one transaction."""
    now = utc_now()
    with transaction(database) as connection:
        rows = connection.execute(
            "SELECT * FROM actions WHERE batch_id = ? ORDER BY batch_seq", (batch_id,)
        ).fetchall()
        if not rows:
            raise ActionNotFound(batch_id)
        if all(row["status"] != "pending" for row in rows):
            return [_action(row) for row in rows]
        if any(row["status"] != "pending" for row in rows):
            raise IllegalTransition("parallel action batch is partially finalized")
        _validate_action_batch_results(rows, results)

        task_row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (rows[0]["task_id"],)
        ).fetchone()
        if task_row is None:
            raise TaskNotFound(rows[0]["task_id"])
        cancelled = _abandons_in_flight_tool(task_row["status"])
        if not cancelled and (
            task_row["status"] != "waiting_for_tool"
            or task_row["pending_action_id"] != rows[0]["action_id"]
        ):
            raise IllegalTransition("task is not waiting for this action batch")
        _settle_actions(
            connection,
            rows=rows,
            results=results,
            task_row=task_row,
            trace_id=trace_id,
            now=now,
            cancelled=cancelled,
            distill=frozenset(),
        )
        updated = connection.execute(
            "SELECT * FROM actions WHERE batch_id = ? ORDER BY batch_seq", (batch_id,)
        ).fetchall()
    return [_action(row) for row in updated]


def complete_action(
    database: Database,
    action_id: str,
    *,
    receipt: Json,
    ok: bool,
    trace_id: str,
    distill_action: bool = False,
) -> Action:
    """Persist one receipt and release the task — `_settle_actions` at width one."""
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM actions WHERE action_id = ?", (action_id,)
        ).fetchone()
        if row is None:
            raise ActionNotFound(action_id)
        if row["status"] != "pending":
            return _action(row)
        task_row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (row["task_id"],)
        ).fetchone()
        _settle_actions(
            connection,
            rows=[row],
            results={action_id: {"receipt": receipt, "ok": ok}},
            task_row=task_row,
            trace_id=trace_id,
            now=now,
            cancelled=_abandons_in_flight_tool(task_row["status"]),
            distill=frozenset({action_id}) if distill_action else frozenset(),
        )
        updated = connection.execute(
            "SELECT * FROM actions WHERE action_id = ?", (action_id,)
        ).fetchone()
    return _action(updated)


def park_for_reconciliation(database: Database, action_id: str, *, trace_id: str) -> Task:
    with transaction(database) as connection:
        action_row = connection.execute(
            "SELECT * FROM actions WHERE action_id = ?", (action_id,)
        ).fetchone()
        if action_row is None:
            raise ActionNotFound(action_id)
        task_row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (action_row["task_id"],)
        ).fetchone()
        if action_row["status"] != "pending" or task_row["pending_action_id"] != action_id:
            raise IllegalTransition("action cannot await reconciliation")
        if task_row["status"] not in {
            "running",
            "waiting_for_tool",
            "waiting_for_external_condition",
        }:
            raise IllegalTransition("task cannot await reconciliation")
        if task_row["status"] == "waiting_for_external_condition":
            # A re-park while the verify handler is polled with backoff. The
            # task is already waiting, so this bumps the row without claiming a
            # transition happened -- `waiting -> waiting` is not one, and an
            # audit line saying it is would be noise.
            connection.execute(
                "UPDATE tasks SET version = version + 1, updated_at = ? WHERE task_id = ?",
                (utc_now(), action_row["task_id"]),
            )
        else:
            _apply_transition(
                connection, task_row, "waiting_for_external_condition", trace_id=trace_id
            )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=task_row["session_id"],
            task_id=action_row["task_id"],
            event_type="reconciliation_started",
            payload={"action_id": action_id, "tool_id": action_row["tool_id"]},
        )
        updated = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (action_row["task_id"],)
        ).fetchone()
    return _task(updated)


def record_send_attempt(database: Database, action_id: str, *, trace_id: str) -> bool:
    """Commit the ambiguity marker before a fire-and-forget network send."""
    with transaction(database) as connection:
        action_row = connection.execute(
            "SELECT * FROM actions WHERE action_id = ?", (action_id,)
        ).fetchone()
        if action_row is None:
            raise ActionNotFound(action_id)
        task_row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (action_row["task_id"],)
        ).fetchone()
        if (
            action_row["status"] != "pending"
            or not action_row["requires_confirmation"]
            or action_row["confirmed_at"] is None
        ):
            raise IllegalTransition("send is not confirmed and pending")
        prior = connection.execute(
            "SELECT 1 FROM events WHERE task_id = ? AND type = 'send_attempt_recorded' "
            "AND json_extract(payload, '$.action_id') = ? LIMIT 1",
            (action_row["task_id"], action_id),
        ).fetchone()
        if prior is not None:
            return False
        events.append(
            connection,
            trace_id=trace_id,
            session_id=task_row["session_id"],
            task_id=action_row["task_id"],
            event_type="send_attempt_recorded",
            payload={"action_id": action_id, "tool_id": action_row["tool_id"]},
        )
    return True


def route_external_ambiguity(database: Database, action_id: str, *, trace_id: str) -> Task:
    """Park an ambiguous fire-and-forget action for an explicit user decision."""
    with transaction(database) as connection:
        action_row = connection.execute(
            "SELECT * FROM actions WHERE action_id = ?", (action_id,)
        ).fetchone()
        if action_row is None:
            raise ActionNotFound(action_id)
        task_row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (action_row["task_id"],)
        ).fetchone()
        if action_row["status"] != "pending":
            return _task(task_row)
        events.append(
            connection,
            trace_id=trace_id,
            session_id=task_row["session_id"],
            task_id=action_row["task_id"],
            event_type="external_ambiguity_routed",
            payload={"action_id": action_id, "tool_id": action_row["tool_id"]},
        )
        _apply_transition(
            connection,
            task_row,
            "waiting_for_user",
            trace_id=trace_id,
            result=(
                "The external send may have happened. Resolve it explicitly; "
                "it will not retry automatically."
            ),
        )
        updated = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (action_row["task_id"],)
        ).fetchone()
    return _task(updated)


def park_for_guidance(database: Database, task_id: str, *, question: str, trace_id: str) -> Task:
    """Stop a task that cannot proceed on its own and ask the operator.

    The alternative is failing, which throws away receipts already earned and
    tells the operator nothing they can act on — a weather task died this way
    on 2026-08-09 having twice fetched the forecast it needed. Parking keeps
    the work resumable through the reply path that already exists, and the
    question rides `result` so every surface that shows a task shows it.

    Deliberately not a new waiting state: `waiting_for_user` already means
    "the human is the next mover", and `reply` already resumes from it.
    """
    with transaction(database) as connection:
        row = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFound(task_id)
        events.append(
            connection,
            trace_id=trace_id,
            session_id=row["session_id"],
            task_id=task_id,
            event_type="guidance_requested",
            payload={"question": question},
        )
        _apply_transition(connection, row, "waiting_for_user", trace_id=trace_id, result=question)
        updated = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return _task(updated)


def deny_decision(
    database: Database,
    task_id: str,
    *,
    trace_id: str,
    tool_id: str,
    reason: str,
    details: dict[str, Any] | None = None,
) -> Task:
    return record_strike(
        database,
        task_id,
        trace_id=trace_id,
        event_type="action_denied",
        payload={"reason": reason, "tool_id": tool_id} | (details or {}),
    )


def confirm_action(database: Database, task_id: str, action_id: str, *, trace_id: str) -> Action:
    now = utc_now()
    with transaction(database) as connection:
        task_row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        row = connection.execute(
            "SELECT * FROM actions WHERE action_id = ? AND task_id = ?", (action_id, task_id)
        ).fetchone()
        if task_row is None:
            raise TaskNotFound(task_id)
        if row is None:
            raise ActionNotFound(action_id)
        if (
            task_row["status"] != "waiting_for_user"
            or task_row["pending_action_id"] != action_id
            or row["status"] != "pending"
            or not row["requires_confirmation"]
        ):
            raise ValueError("action is not awaiting confirmation")
        if arguments_hash(json.loads(row["arguments"])) != row["arguments_hash"]:
            raise ValueError("action arguments changed; a new confirmation is required")
        external_row = connection.execute(
            "SELECT * FROM external_calls WHERE action_id = ?", (action_id,)
        ).fetchone()
        if external_row is not None:
            disclosure = {
                "tool_id": external_row["tool_id"],
                "provider": external_row["provider"],
                "host": external_row["host"],
                "data_categories": json.loads(external_row["data_categories"]),
                "opt_in_source": external_row["opt_in_source"],
            }
            if content_hash(canonical_json(disclosure)) != row["disclosure_hash"]:
                raise ValueError("external disclosure changed; a new confirmation is required")
        connection.execute(
            "UPDATE actions SET confirmed_at = ?, updated_at = ? WHERE action_id = ?",
            (now, now, action_id),
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=task_row["session_id"],
            task_id=task_id,
            event_type="confirmation_granted",
            payload={
                "action_id": action_id,
                "arguments_hash": row["arguments_hash"],
                "disclosure_hash": row["disclosure_hash"],
                "tool_id": row["tool_id"],
            },
        )
        _apply_transition(connection, task_row, "running", trace_id=trace_id)
        jobs.enqueue_in_transaction(
            connection,
            kind="agent_step",
            payload={"task_id": task_id, "trace_id": trace_id},
            priority=1,
        )
        updated = connection.execute(
            "SELECT * FROM actions WHERE action_id = ?", (action_id,)
        ).fetchone()
    return _action(updated)


def reply(database: Database, task_id: str, answer: str, *, trace_id: str) -> Task:
    if not answer.strip():
        raise ValueError("reply must not be empty")
    waiting = get(database, task_id)
    if waiting.status != "waiting_for_user" or waiting.pending_action_id is not None:
        raise ValueError("task is not awaiting a reply")
    question = waiting.result

    def enqueue_step(connection: sqlite3.Connection) -> None:
        jobs.enqueue_in_transaction(
            connection,
            kind="agent_step",
            payload={"task_id": task_id, "trace_id": trace_id},
            priority=1,
        )
        event = events.append(
            connection,
            trace_id=trace_id,
            session_id=waiting.session_id,
            task_id=task_id,
            event_type="user_replied",
            payload={"answer": answer.strip(), "question": question},
        )
        jobs.enqueue_in_transaction(
            connection,
            kind="extract",
            payload={
                "source_kind": "task_reply",
                "source_event_id": event.event_id,
                "session_id": waiting.session_id,
                "task_id": task_id,
                "trace_id": trace_id,
            },
        )

    return transition(
        database,
        task_id,
        "running",
        trace_id=trace_id,
        result=f"User reply: {answer.strip()}",
        after_update=enqueue_step,
    )


def cancel(database: Database, task_id: str, *, trace_id: str) -> Task:
    current = get(database, task_id)

    def cancel_pending(connection: sqlite3.Connection) -> None:
        _settle_pending_action_on_exit(
            connection,
            task_id,
            pending_action_id=current.pending_action_id,
            status=current.status,
        )

    cancelled = transition(
        database,
        task_id,
        "cancelled",
        trace_id=trace_id,
        expected_version=current.version,
        after_update=cancel_pending,
    )
    if current.status != "waiting_for_tool":
        # No graph node can still be flushing writes at confirmation/question
        # boundaries. A running tool's owning iteration performs this cleanup.
        graph_checkpoints.delete_thread(database, task_id)
    return cancelled


def recent_observations(
    database: Database, task_id: str, *, limit: int = 16, event_limit: int = 8
) -> list[Json]:
    """Receipts and plan-relevant feedback, oldest first.

    Capped per source and never truncated across the two together. A single
    `[-limit:]` over the union made every recorded event evict the oldest
    receipt, which is wrong twice over. It loses evidence — a loop the agent is
    already reporting as `loop_detected` pushes out the very receipts the
    criteria resolve against — and it moves the *first* observation, which is
    where the assembled prompt's stable prefix ends. Once that shifts, the
    serving stack rewinds to before it and re-reads the whole context:
    `task_bd7c6f2a` (2026-08-08) re-prefilled 15,759 tokens in 13.27s on a call
    carrying ~1,200 tokens of new content, twice in one task.

    Sized to what live tasks reach — p90 is 7 actions and the worst seen is 16
    — so an ordinary task now appends without ever shifting. Total volume is
    still bounded by the context token budget, which admits newest-first.
    """
    with closing(database.connect()) as connection:
        action_rows = connection.execute(
            "SELECT action_id, step_id, tool_id, status, receipt, updated_at FROM actions "
            "WHERE task_id = ? AND receipt IS NOT NULL ORDER BY updated_at DESC, rowid DESC LIMIT ?",
            (task_id, limit),
        ).fetchall()
        # A successful plan publication resolves the feedback that was measured
        # against the plan it replaces, and such feedback has no model-context
        # life past that boundary — its imperative payload only argues for
        # undoing the repair. Two event shapes are plan-scoped:
        #
        # `plan_rejected` names a plan that no longer exists; keeping it made
        # the model revise the corrected plan repeatedly (task_9f3fba1f).
        # `action_denied` with `tool_not_allowed` is the same defect one event
        # type over: its `allowed_tools` is the *step's* tool list at denial
        # time (graph.py), so a revision replaces the very steps it was
        # measured against. task_1a86314f (2026-08-06) carried a denial of
        # `mcp.gmail.get_message` across two revisions until the active step's
        # only tool was `get_message` and its own context said that tool was
        # not allowed. It revised `get_message` back out, leaving only the
        # completed listing step, and died on P5_REVISION_PROGRESS.
        #
        # Every other denial — `host_not_allowed` above all — is a registry or
        # egress fact no revision can repair, so it keeps replaying. Dropping
        # those would make the model relearn them by spending the strike again.
        event_rows = connection.execute(
            "SELECT type, payload, created_at FROM events WHERE task_id = ? AND type IN "
            "('invalid_decision_output','action_denied','loop_detected','decision_refused',"
            "'user_replied','plan_rejected') "
            "AND (NOT (type = 'plan_rejected' OR (type = 'action_denied' "
            "AND json_extract(payload, '$.reason') = 'tool_not_allowed')) "
            "OR event_seq > COALESCE(("
            "SELECT MAX(boundary.event_seq) FROM events AS boundary "
            "WHERE boundary.task_id = ? "
            "AND boundary.type IN ('plan_committed','plan_revised')), 0)) "
            "ORDER BY event_seq DESC LIMIT ?",
            (task_id, task_id, event_limit),
        ).fetchall()
    values = [
        {
            "kind": "action",
            "action_id": row["action_id"],
            # Observations are task-wide but completion criteria resolve `latest`
            # per step, so an observation from another step can look like
            # evidence the active step does not actually have. Naming the step
            # each receipt belongs to makes that boundary visible rather than
            # something the model has to infer from a refusal.
            "step_id": row["step_id"],
            "tool_id": row["tool_id"],
            "status": row["status"],
            "receipt": json.loads(row["receipt"]),
            "created_at": row["updated_at"],
        }
        for row in action_rows
    ]
    values.extend(
        {
            "kind": "event",
            "type": row["type"],
            "payload": json.loads(row["payload"]),
            "created_at": row["created_at"],
        }
        for row in event_rows
    )
    return sorted(values, key=lambda value: value["created_at"])
