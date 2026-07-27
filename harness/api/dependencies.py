"""Authentication, operator-context, and secret-policy guards.

Every guard here is fail-closed and stays explicit at the router boundary that
uses it: the factories remove the copy of the code, not the decision to apply
it. A router that wants a feature-gated operator surface must still say so.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable, Iterator

from fastapi import HTTPException, Request
from pydantic import BaseModel

from harness.config import Settings
from harness.ids import new_id
from harness.memory import secrets
from harness.store import events
from harness.store.db import Database, transaction


def bearer_dependency(settings: Settings) -> Callable[[Request], object]:
    async def require_bearer(request: Request) -> None:
        if settings.server.host == "127.0.0.1":
            return
        provided = request.headers.get("authorization", "")
        expected = f"Bearer {settings.server.bearer_token}"
        if not hmac.compare_digest(provided.encode(), expected.encode()):
            raise HTTPException(status_code=401, detail="invalid bearer token")

    return require_bearer


def require_operator_context(request: Request) -> None:
    """Refuse a request that declares itself a tool execution.

    Contract for the ``x-nous-tool-execution`` header: any component that
    makes an HTTP call to this API *on behalf of a tool execution* MUST
    attach it. Nothing in ``harness/`` or ``servers/`` makes such a call
    today, so the header is defence in depth behind the egress private-IP
    denial (which is what actually keeps a tool off 127.0.0.1) — not the
    primary control. Keep it attached to every state-changing endpoint a
    tool context must never reach, so the guard is already in place if such
    a component is ever added.
    """
    if "x-nous-tool-execution" in request.headers:
        raise HTTPException(status_code=403, detail="tool execution context is forbidden")


def feature_operator_dependency(
    is_enabled: Callable[[], bool], *, disabled_detail: str
) -> Callable[[Request], object]:
    """Build the operator guard for a feature-gated surface.

    The gate is checked before the tool-execution header, so a request to a
    disabled feature reports 409 whatever context it claims to come from —
    the same order the hand-written guards used.
    """

    async def dependency(request: Request) -> None:
        if not is_enabled():
            raise HTTPException(status_code=409, detail=disabled_detail)
        require_operator_context(request)

    return dependency


def _string_leaves(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _string_leaves(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _string_leaves(item)


def check_model_secrets(value: BaseModel) -> secrets.SecretMatch | None:
    # Scan string fields individually: compact model_dump_json() fuses the
    # whole body into one whitespace-free token whose aggregate entropy
    # exceeds the detector's threshold, rejecting inputs that contain no
    # secret anywhere (observed on the first real server registration).
    for leaf in _string_leaves(value.model_dump()):
        match = secrets.check(leaf)
        if match is not None:
            return match
    return None


def record_secret_rejection(database: Database, pattern: str) -> None:
    with transaction(database) as connection:
        events.append(
            connection,
            trace_id=new_id("trace"),
            event_type="secret_rejected",
            payload={"pattern": pattern},
        )


def secret_rejector(database: Database, *, detail: str) -> Callable[[BaseModel], None]:
    """Build the request-body secret check for one surface.

    The event is recorded before the refusal in every case; only the operator
    detail string differs between surfaces.
    """

    def reject(value: BaseModel) -> None:
        match = check_model_secrets(value)
        if match is not None:
            record_secret_rejection(database, match.pattern)
            raise HTTPException(status_code=400, detail=detail)

    return reject
