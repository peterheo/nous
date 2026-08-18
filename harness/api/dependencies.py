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

# The companion scope, `BUILD_SPEC_MOBILE.md` §5.1. This table is the whole of
# what a credential on a device can reach; classing is deny-by-default, so a
# route added later is operator-only until someone puts it here, and putting it
# here needs a spec amendment. Keyed by (method, route path template) — the
# template, not the request path, so a task id cannot smuggle a match.
COMPANION_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/health"),
        ("POST", "/chat"),
        ("GET", "/sessions"),
        ("POST", "/task"),
        ("POST", "/task-session"),
        ("GET", "/task/{task_id}"),
        ("GET", "/tasks"),
        ("POST", "/task/{task_id}/confirm"),
        ("POST", "/task/{task_id}/reply"),
        ("POST", "/task/{task_id}/cancel"),
        ("POST", "/voice/transcribe"),
        ("POST", "/voice/speak"),
        # Filing feedback only (§5.1 amended 2026-08-16). Reading the fix list,
        # resolving a row, and escalating one into a Phase 9 correction are
        # operator-only: escalation forfeits standing authority, which is a
        # management act and does not belong on a device.
        ("POST", "/feedback"),
        # Management surfaces opened to the device (§5.1 amended 2026-08-18,
        # operator direction). Four surfaces, reads and writes both. Everything
        # below this line was operator-only until that date, so the §9 clause
        # "no companion reach into management surfaces" now reads exactly as
        # narrow as this list and no wider: /mcp/*, /code/*, /schedule*,
        # /template*, session partition, the fix list's read and resolve and
        # escalate routes, and the two acts named beside their surfaces below
        # all stay closed.
        #
        # Memory, including core memory. The device can read, write, correct,
        # partition, and delete what the system believes, and approve a pending
        # core-memory revision.
        ("GET", "/memory"),
        ("POST", "/memory"),
        ("GET", "/memory/{memory_id}/provenance"),
        ("PATCH", "/memory/{memory_id}"),
        ("DELETE", "/memory/{memory_id}"),
        ("POST", "/memory/{memory_id}/confirm"),
        ("POST", "/memory/{memory_id}/lifecycle"),
        ("POST", "/memory/{memory_id}/partition"),
        ("GET", "/core-memory"),
        ("GET", "/core-memory/pending"),
        ("PUT", "/core-memory"),
        ("POST", "/core-memory/approve"),
        # Ingestion: source registration and scoping, and the review queue.
        ("GET", "/ingest/source"),
        ("POST", "/ingest/source"),
        ("PUT", "/ingest/source/{source_id}/tools"),
        ("POST", "/ingest/source/{source_id}/disable"),
        ("GET", "/ingest/review"),
        ("POST", "/ingest/review/{review_id}/resolve"),
        # Grants and the trust ledger, minus escalation. `POST
        # /grants/corrections` is NOT here: recording a correction suspends a
        # standing grant and resets its evidence window, which is the same act
        # `POST /feedback/{id}/escalate` was held back for in 2026-08-16.
        # Filing is free from a device; forfeiting earned authority is not.
        ("GET", "/grants"),
        ("GET", "/grants/eligibility"),
        ("POST", "/grants"),
        ("POST", "/grants/{grant_id}/revoke"),
        ("POST", "/grants/{grant_id}/reinstate"),
        # Lifecycle review and the initiative inbox and mutes. Ratifying or
        # retiring an initiative *class* stays operator-only for the same
        # reason as escalation: a class is a standing licence to speak
        # unprompted, and granting one is a governance act, not an inbox act.
        ("GET", "/lifecycle/report"),
        ("GET", "/lifecycle/digests"),
        ("POST", "/lifecycle/digest/{digest_id}/resolve"),
        ("GET", "/initiative"),
        ("GET", "/initiative/inbox"),
        ("POST", "/initiative/inbox/{message_id}/read"),
        ("POST", "/initiative/mute"),
        ("POST", "/initiative/unmute"),
    }
)


def _presents(header: str, token: str) -> bool:
    """Constant-time credential check, and the only one in the codebase.

    An empty ``token`` never matches: the expected value would be ``"Bearer "``,
    which a request can present literally. Startup validation already refuses
    every configuration that could get here with one, so this is the second
    lock on the same door rather than a live branch.
    """
    if not token:
        return False
    expected = f"Bearer {token}"
    return hmac.compare_digest(header.encode(), expected.encode())


def _route_key(request: Request) -> tuple[str, str] | None:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return None if path is None else (request.method, path)


def bearer_dependency(settings: Settings) -> Callable[[Request], object]:
    """Authenticate, then class the route against the presented credential.

    The app mounts this once, so operator-only is the structural default and a
    companion-classed route is an entry in the table above rather than an
    omission anywhere. An out-of-scope refusal is Starlette's own 404, byte for
    byte: a credential that cannot reach the management surface should not be
    able to learn it exists either.
    """

    async def require_bearer(request: Request) -> None:
        # Default operator: an unenforced deployment is loopback-only, so there
        # is no companion in play. Route classing is coarse -- a route is in the
        # table or it is not -- but a classed route may still carry a field only
        # the operator may set, and that decision needs the credential class.
        request.state.companion = False
        enforced = settings.server.require_bearer == "always" or settings.server.host != "127.0.0.1"
        if not enforced:
            return
        header = request.headers.get("authorization", "")
        if _presents(header, settings.server.bearer_token):
            return
        if _presents(header, settings.server.companion_token):
            request.state.companion = True
            if _route_key(request) in COMPANION_ROUTES:
                return
            raise HTTPException(status_code=404, detail="Not Found")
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
