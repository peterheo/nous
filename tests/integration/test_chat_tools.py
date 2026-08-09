"""The chat turn's bounded tool loop (BUILD_SPEC §6.1; DECISIONS.md 2026-08-09).

§6.1 step 6 allowed exactly one tool round, so a turn could read a file or
grep, never both, and never grep for what the read just found. The loop is now
bounded rather than singular — which makes the round count a budget, and a
budget is only real if it is spent and enforced in code.

What must stay true is the closed set: the model chooses *among* offered tools
and can never widen the offer. Every tool reachable from a chat turn is
local and side-effect-free, because the turn has no action row to hang an
external call on (`tools/gateway.py` admits external calls only against a
dispatched action).
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.api.routers.chat import CONTROL_SCHEMA_NAME
from harness.config import AgentSettings, ChatSettings, EmbeddingSettings, Settings
from harness.router.rules import CHAT_TOOLS
from harness.store import events, tasks
from harness.tools.builtin import build_registry

ASK = "what time is it, and what is 2+2"


def client_for(database, fake_llm, **chat):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        agent=AgentSettings(enabled=True),
        chat=ChatSettings(**chat),
    )
    return TestClient(create_app(settings=settings, database=database, llm=fake_llm))


def rounds(fake_llm, *controls):
    fake_llm.add_structured_sequence(CONTROL_SCHEMA_NAME, list(controls))


def test_every_offered_tool_is_local_and_side_effect_free(database, fake_llm):
    """The property that lets the chat turn execute tools at all.

    A chat turn has no action row, so `tools/gateway.py:_admit` would deny any
    external tool anyway — but a tool reaching the offer at all would be a
    denial the user sees as a broken assistant. Prove the offer cannot contain
    one, rather than relying on the gateway to catch it downstream.
    """
    registry = build_registry(write_file_max_bytes=1000, allowed_hosts=())

    for tool_id in CHAT_TOOLS:
        spec = registry.get(tool_id)
        assert spec is not None, f"{tool_id} is offered but not registered"
        assert spec.side_effect_level == "none", tool_id
        assert spec.confirmation_policy == "not_required", tool_id
        assert spec.mcp_server_id is None, tool_id

    assert "write_file" not in CHAT_TOOLS
    assert not any(tool_id.startswith("mcp.") for tool_id in CHAT_TOOLS)


def test_a_turn_chains_tool_calls_and_sees_each_observation(database, fake_llm):
    """The point of the change: round two can act on what round one found."""
    rounds(
        fake_llm,
        {"action": "call_tool", "tool_id": "get_current_time", "arguments": {"zone": "UTC"}},
        {"action": "call_tool", "tool_id": "calculate", "arguments": {"expression": "2+2"}},
        {"action": "respond", "response": "Told you both."},
    )
    client = client_for(database, fake_llm, max_tool_rounds=3)

    response = client.post("/chat", json={"message": ASK})

    assert response.status_code == 200
    assert response.json()["response"] == "Told you both."
    # Three structured calls: two that asked for a tool, one that answered.
    assert len(fake_llm.structured_calls) == 3
    # The third call carried both observations — the model could not have
    # answered from the first alone.
    final = "\n".join(message["content"] for message in fake_llm.structured_calls[-1][1])
    assert "get_current_time" in final and "calculate" in final


def test_the_round_budget_is_spent_and_then_the_turn_answers(database, fake_llm):
    """A budget the model can talk its way past is not a budget.

    The model asks for a tool every time. The turn must stop asking after the
    configured number of rounds and produce an answer from what it has.
    """
    rounds(
        fake_llm,
        *[
            {"action": "call_tool", "tool_id": "calculate", "arguments": {"expression": "1+1"}}
            for _ in range(6)
        ],
    )
    fake_llm.add_chat("", "I ran out of room to keep looking.")
    client = client_for(database, fake_llm, max_tool_rounds=2)

    response = client.post("/chat", json={"message": ASK})

    assert response.status_code == 200
    assert response.json()["response"] == "I ran out of room to keep looking."
    assert len(fake_llm.structured_calls) == 2


def test_a_denied_call_costs_a_round_and_the_model_is_told(database, fake_llm):
    """A denial is an observation, not an exception. The loop continues with
    the refusal visible, exactly as the agent loop treats a denied step."""
    rounds(
        fake_llm,
        {"action": "call_tool", "tool_id": "write_file", "arguments": {"path": "x", "body": "y"}},
        {"action": "respond", "response": "I could not do that."},
    )
    client = client_for(database, fake_llm, max_tool_rounds=3)

    response = client.post("/chat", json={"message": "write to a file"})

    assert response.json()["response"] == "I could not do that."
    denials = [
        event.payload for event in events.list_events(database) if event.type == "tool_denied"
    ]
    assert denials == [{"reason": "tool_not_allowed", "tool_id": "write_file"}]


def test_a_turn_that_needs_no_tool_makes_one_call(database, fake_llm):
    """Offering tools must not cost a round when none is wanted."""
    rounds(fake_llm, {"action": "respond", "response": "Four."})
    client = client_for(database, fake_llm, max_tool_rounds=3)

    assert client.post("/chat", json={"message": ASK}).json()["response"] == "Four."
    assert len(fake_llm.structured_calls) == 1


def test_an_originated_task_comes_back_as_structured_data(database, fake_llm):
    """One tap, not a regex: the client should never have to parse the task id
    back out of prose to offer 'open this task' (MOBILE §5.1 classes
    `GET /task/{id}` companion-yes, so the phone can follow it)."""
    rounds(fake_llm, {"action": "start_task", "goal": "ignored"})
    client = client_for(database, fake_llm, auto_task=True)

    body = client.post("/chat", json={"message": "what's the weather in Barcelona"}).json()

    created = tasks.list_all(database)[0]
    assert body["task"] == {"task_id": created.task_id, "goal": "what's the weather in Barcelona"}
    # The prose still names it, for clients that render text only.
    assert created.task_id in body["response"]


def test_no_task_field_when_the_turn_started_none(database, fake_llm):
    rounds(fake_llm, {"action": "respond", "response": "Four."})
    client = client_for(database, fake_llm, auto_task=True)

    assert client.post("/chat", json={"message": ASK}).json()["task"] is None
