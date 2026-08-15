"""MB8 — the chat progress stream (BUILD_SPEC.md §6.1 step 7, 2026-08-15).

Over the directory's request-flow allocation by five, for the invariant the
deferral existed to protect: **an assistant reply is visible to a client if and
only if it is durable.** Streaming is the only thing in this system that can
break that biconditional, because text on the wire before `commit_turn` returns
is text a `VersionConflict` can strand — the user reads an answer no transcript
contains, no `extract` job sees, and the next turn's `[recent turns]` block does
not carry. Nothing at a lower layer can state this: it is a property of the
route's *delivery*, not of the store.

The other four here are the rules that keep that property true in practice
(§4.2): one terminal frame in last position, no content in a non-terminal frame,
byte-identical behaviour when the client did not ask for a stream, and the idle
gate spanning the generator rather than ending when the response starts.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import AgentSettings, EmbeddingSettings, Settings
from harness.store import sessions

SSE = {"accept": "text/event-stream"}


def script(fake_llm, reply):
    """A turn that answers directly. Any non-smalltalk message gets a control
    call, so both paths have to be scripted for the same reply."""
    fake_llm.add_chat("", reply)
    fake_llm.add_structured("control", {"action": "respond", "response": reply})
    return fake_llm


def client_for(database, fake_llm, **overrides):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        agent=AgentSettings(enabled=True),
        **overrides,
    )
    return TestClient(create_app(settings=settings, database=database, llm=fake_llm))


def frames(body: str) -> list[tuple[str, dict]]:
    """Parse an SSE body into (event, payload) pairs, ignoring comments."""
    out = []
    event = None
    for line in body.splitlines():
        if line.startswith(":") or not line.strip():
            continue
        if line.startswith("event: "):
            event = line[7:]
        elif line.startswith("data: "):
            assert event is not None, "a data line must follow an event line"
            out.append((event, json.loads(line[6:])))
            event = None
    return out


def test_a_reply_reaches_the_client_only_after_the_commit_that_makes_it_durable(
    database, fake_llm, monkeypatch
):
    """The biconditional the SSE deferral was protecting.

    Red-before-green here means the *inverse* build: a stream that emitted the
    reply before `commit_turn` returned would pass every other test in this
    file and fail this one, which is why it is written first.
    """
    script(fake_llm, "The database uses Postgres.")

    def explode(*args, **kwargs):
        raise sessions.VersionConflict("session moved")

    monkeypatch.setattr(sessions, "commit_turn", explode)
    client = client_for(database, fake_llm)

    response = client.post("/chat", json={"message": "what database?"}, headers=SSE)

    assert response.status_code == 200, "the stream itself succeeded; the turn did not"
    body = response.text
    assert "Postgres" not in body, "a reply that was never committed must never be seen"
    parsed = frames(body)
    assert [name for name, _ in parsed if name == "turn"] == []
    assert parsed[-1][0] == "error"
    assert parsed[-1][1]["status"] == 409
    assert parsed[-1][1]["trace_id"]
    assert sessions.list_turns(database, parsed[0][1]["session_id"]) == []


@pytest.mark.parametrize(
    ("message", "scripted"),
    [
        ("what database?", "Postgres."),  # plain turn
        ("hi", "Hello."),  # smalltalk, no control call
    ],
)
def test_every_stream_ends_with_exactly_one_terminal_frame(database, fake_llm, message, scripted):
    """A stream that ends without one is a failure the client reports as such,
    so 'exactly one, in last position' is what makes the client's own error
    handling possible at all."""
    script(fake_llm, scripted)
    client = client_for(database, fake_llm)

    parsed = frames(client.post("/chat", json={"message": message}, headers=SSE).text)

    terminal = [index for index, (name, _) in enumerate(parsed) if name in {"turn", "error"}]
    assert terminal == [len(parsed) - 1], "exactly one terminal frame, in last position"
    assert parsed[0][0] == "accepted", "accepted is always first and carries the session id"
    assert parsed[0][1]["session_id"]


def test_a_non_terminal_frame_carries_no_content(database, fake_llm):
    """§4.2 rule 4. Frames report that work is happening, never what it found:
    a progress channel that leaked an observation would be a second, unlabelled
    path for untrusted text to reach a client."""
    script(fake_llm, "Secret-Sauce-Reply.")
    client = client_for(database, fake_llm)

    parsed = frames(client.post("/chat", json={"message": "what database?"}, headers=SSE).text)

    for name, payload in parsed[:-1]:
        rendered = json.dumps(payload)
        assert "Secret-Sauce-Reply" not in rendered, f"{name} frame carried reply prose"
        for forbidden in ("receipt", "observation", "output", "response"):
            assert forbidden not in payload, f"{name} frame carried {forbidden}"


def test_a_client_that_did_not_ask_for_a_stream_gets_exactly_what_it_got_before(database, fake_llm):
    """Content negotiation, not a new behaviour. Every other Accept answers
    byte-identically, which is what keeps one response model on both clients."""
    script(fake_llm, "Postgres.")
    client = client_for(database, fake_llm)

    default = client.post("/chat", json={"message": "what database?"})
    explicit = client.post(
        "/chat", json={"message": "what database?"}, headers={"accept": "application/json"}
    )

    assert default.status_code == explicit.status_code == 200
    assert default.headers["content-type"].startswith("application/json")
    for response in (default, explicit):
        body = response.json()
        assert set(body) == {"session_id", "turn_id", "response", "trace_id", "task"}
        assert body["response"] == "Postgres."


async def test_background_work_never_runs_against_a_streamed_turn(database, fake_llm):
    """The hole this change opens, closed in the same milestone.

    `track_chat_activity` calls `chat_finished()` in a `finally` around
    `call_next`, and `call_next` returns when the response *starts* — for a
    `StreamingResponse` that is before a byte of the body generator has run.
    Every streamed turn would then execute with the chat marked inactive, and
    `can_run_p1` would admit background work against a live interactive turn
    for the turn's whole life. The middleware must span the generator.

    Sampled from outside the request rather than from the response body: every
    in-process ASGI client buffers, so frame *ordering* is not observable, but
    the gate's state during an in-flight turn is exactly the invariant anyway.
    """
    import asyncio

    import httpx

    script(fake_llm, "Postgres.")
    # Both model entry points are gated: a non-smalltalk turn answers through
    # `chat_structured`, so holding only `chat` would let the turn finish before
    # the sample and pass for the wrong reason.
    slow = asyncio.Event()
    original_chat, original_structured = fake_llm.chat, fake_llm.chat_structured

    async def gated_chat(messages):
        await slow.wait()
        return await original_chat(messages)

    async def gated_structured(messages, **kwargs):
        await slow.wait()
        return await original_structured(messages, **kwargs)

    fake_llm.chat = gated_chat
    fake_llm.chat_structured = gated_structured
    app = create_app(
        settings=Settings(
            embeddings=EmbeddingSettings(dimension=8), agent=AgentSettings(enabled=True)
        ),
        database=database,
        llm=fake_llm,
    )
    activity = app.state.activity
    assert activity.can_run_p1() is True, "the gate starts open"

    async def turn() -> str:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            response = await client.post("/chat", json={"message": "what database?"}, headers=SSE)
            return response.text

    running = asyncio.create_task(turn())
    await asyncio.sleep(0.05)
    assert activity.can_run_p1() is False, (
        "background work must not be admitted while a streamed turn is in flight"
    )

    slow.set()
    body = await running
    assert "event: turn" in body
    assert activity.can_run_p1() is True, "and the gate reopens once the turn is over"
