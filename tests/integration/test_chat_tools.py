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

from pathlib import Path

from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.chat.prompts import CONTROL_SCHEMA_NAME
from harness.config import (
    AgentSettings,
    ChatSettings,
    EmbeddingSettings,
    Settings,
    WorkspaceSettings,
)
from harness.router.rules import CHAT_TOOLS
from harness.store import events, tasks
from harness.tools.builtin import build_registry

ASK = "what time is it, and what is 2+2"


def client_for(database, fake_llm, *, workspace: Path | None = None, **chat):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        agent=AgentSettings(enabled=True),
        chat=ChatSettings(**chat),
        **({"workspace": WorkspaceSettings(root=workspace)} if workspace else {}),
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


def test_a_turn_chains_tool_calls_and_sees_each_observation(database, fake_llm, tmp_path):
    """The point of the change: round two can act on what round one found."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    rounds(
        fake_llm,
        {"action": "call_tool", "tool_id": "list_directory", "arguments": {"path": "."}},
        {"action": "call_tool", "tool_id": "calculate", "arguments": {"expression": "2+2"}},
        {"action": "respond", "response": "Told you both."},
    )
    client = client_for(database, fake_llm, workspace=workspace, max_tool_rounds=3)

    response = client.post("/chat", json={"message": ASK})

    assert response.status_code == 200
    assert response.json()["response"] == "Told you both."
    # Three structured calls: two that asked for a tool, one that answered.
    assert len(fake_llm.structured_calls) == 3
    # The third call carried both observations — the model could not have
    # answered from the first alone.
    final = "\n".join(message["content"] for message in fake_llm.structured_calls[-1][1])
    assert "list_directory" in final and "calculate" in final
    # Both must have *run*: a denied tool also names itself in its observation,
    # so asserting the id alone would pass on two refusals.
    assert final.count('"ok":true') == 2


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


def system_prompt_of(fake_llm) -> str:
    """The system message the model actually saw on the first decision."""
    return fake_llm.structured_calls[0][1][0]["content"]


def test_every_capability_the_turn_has_is_named_in_the_prompt(database, fake_llm):
    """Capabilities compose; the prompt must too.

    Offering local tools and being able to start a task are independent, and a
    turn can have both. Selecting one clause of three silently dropped the
    task instruction the moment tools became universal — the model was never
    told it could start one, and fell back to "check a weather app", which is
    the one sentence NO_TOOLS_CLAUSE exists to prevent.
    """
    rounds(fake_llm, {"action": "respond", "response": "ok"})
    client = client_for(database, fake_llm, auto_task=True)

    client.post("/chat", json={"message": ASK})

    system = system_prompt_of(fake_llm)
    assert "call_tool" in system, "the tool mechanism is unnamed"
    assert "start_task" in system, "the task route is unnamed while tools are offered"


def test_a_turn_with_neither_capability_still_names_the_task_route(database, fake_llm):
    """Smalltalk offers no tools; with origination off there is nothing to
    offer at all, and the measured no-tools wording must be what lands."""
    fake_llm.add_chat("", "Hello.")
    client = client_for(database, fake_llm)

    client.post("/chat", json={"message": "hi"})

    assert fake_llm.chat_calls, "a smalltalk turn still answers"
    system = fake_llm.chat_calls[0][0]["content"]
    assert "durable task" in system


def test_a_finished_task_is_answerable_on_the_next_turn(database, fake_llm, trace_id):
    """The promise the origination reply makes must be one the turn can keep.

    A task ran, produced an answer, and stored it. Chat could not see task
    state at all, so "tell me whenever you're ready" was unanswerable by
    construction and the model degraded to "check a weather app" — with the
    answer sitting in the database the whole time.
    """
    from harness.config import AgentSettings as Budgets

    task = tasks.create(
        database,
        goal="what is the weather tomorrow",
        budgets=Budgets().budget_snapshot(),
        session_id=None,
        trace_id=trace_id,
        enqueue=False,
    )
    rounds(fake_llm, {"action": "respond", "response": "ok"})
    client = client_for(database, fake_llm, auto_task=True)
    session_id = client.post("/chat", json={"message": ASK}).json()["session_id"]

    # A task in this session that has finished with an answer.
    finished = tasks.create(
        database,
        goal="what is the weather tomorrow",
        budgets=Budgets().budget_snapshot(),
        session_id=session_id,
        trace_id=trace_id,
        enqueue=False,
    )
    tasks.transition(database, finished.task_id, "planning", trace_id=trace_id)
    tasks.transition(database, finished.task_id, "running", trace_id=trace_id)
    tasks.transition(
        database,
        finished.task_id,
        "completed",
        trace_id=trace_id,
        result="High near 96F with afternoon thunderstorms.",
    )

    fake_llm.structured_calls.clear()
    rounds(fake_llm, {"action": "respond", "response": "Here it is."})
    client.post(
        "/chat", json={"message": "tell me whenever you're ready", "session_id": session_id}
    )

    context = "\n".join(m["content"] for m in fake_llm.structured_calls[0][1])
    assert "High near 96F with afternoon thunderstorms." in context, (
        "the answer never reached the model"
    )
    assert finished.task_id in context
    assert task.task_id not in context, "a task from another session must not leak in"


# --------------------------------------------------------------------------
# Why a turn stopped repeating itself (2026-08-16)
# --------------------------------------------------------------------------


def test_an_identical_second_call_is_not_run_twice(database, fake_llm):
    """The guard the agent loop has and the chat turn did not.

    `agent/graph.py:369` fails a task on three identical observations and
    `agent/execution.py:72` tells the model not to repeat a call; a chat turn
    had neither, and relied on the round budget or a malformed decision to
    stop. Re-running the tool would also spend a real call to learn nothing.
    """
    rounds(
        fake_llm,
        {"action": "call_tool", "tool_id": "calculate", "arguments": {"expression": "2+2"}},
        {"action": "call_tool", "tool_id": "calculate", "arguments": {"expression": "2+2"}},
        {"action": "respond", "response": "Still four."},
    )
    client = client_for(database, fake_llm, max_tool_rounds=3)

    response = client.post("/chat", json={"message": ASK})

    assert response.json()["response"] == "Still four."
    started = [event for event in events.list_events(database) if event.type == "tool_started"]
    assert len(started) == 1, "the repeat must not reach the gateway a second time"
    final = "\n".join(message["content"] for message in fake_llm.structured_calls[-1][1])
    assert "already called" in final, "a refusal that names no alternative teaches nothing"


def test_a_call_tool_decision_cannot_omit_the_tool_it_wants(database, fake_llm):
    """`required: ["action"]` let the model emit an unexecutable decision.

    Captured live 2026-08-16: `{"action":"call_tool","arguments":{"glob":"*deploy*"}}`
    with no `tool_id`. The loop broke and answered, so a turn ended early for a
    reason nothing recorded. The grammar is prevention — the branch below is
    still the enforcement boundary, exactly as `agent/schema.py:65` puts it.
    """
    from harness.chat.prompts import CONTROL_SCHEMA

    branches = {
        branch["properties"]["action"]["const"]: branch for branch in CONTROL_SCHEMA["oneOf"]
    }

    assert set(branches) == {"respond", "call_tool", "call_tools", "start_task"}
    assert "tool_id" in branches["call_tool"]["required"]
    assert "calls" in branches["call_tools"]["required"]
    assert "response" in branches["respond"]["required"]
    assert branches["start_task"]["required"] == ["action"], (
        "start_task carries no goal field: the harness supplies the user's own words"
    )


def test_a_denial_names_the_tools_that_do_exist(database, fake_llm):
    """11 of 12 all-time denials were for a tool that was never registered.

    `get_weather` was invented outright; `start_task` and `task` were the model
    reaching for task origination through the tool channel — the right
    capability, the wrong mechanism, which a bare `tool_not_allowed` cannot
    correct. The guidance is a second observation rather than a richer receipt,
    because a failed receipt's `output` is somewhere completion criteria resolve
    evidence paths and a denial is not evidence.
    """
    rounds(
        fake_llm,
        {"action": "call_tool", "tool_id": "get_weather", "arguments": {"city": "Falls Church"}},
        {"action": "respond", "response": "I cannot check that here."},
    )
    client = client_for(database, fake_llm, max_tool_rounds=3)

    client.post("/chat", json={"message": ASK})

    final = "\n".join(message["content"] for message in fake_llm.structured_calls[-1][1])
    assert '"error":"tool_not_allowed"' in final, "the denial itself still reaches the model"
    assert "There is no tool `get_weather`" in final
    assert "calculate" in final, "the tools that do exist must be named"
    assert "`start_task` is an action, never a tool_id" in final, (
        "six denials were this exact confusion"
    )


# --------------------------------------------------------------------------
# Independent calls in one round (2026-08-16)
# --------------------------------------------------------------------------


def test_independent_calls_run_in_one_round_and_keep_declared_order(database, fake_llm, tmp_path):
    """Every chat tool is `parallel_safe` and the turn could not say so.

    The agent graph has admitted parallel batches since 2026-08-08; a chat turn
    had one `tool_id` per decision, so two independent reads cost two of the
    three rounds. Declared order is the contract the receipts are read in —
    completion timing must not decide it.
    """
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    rounds(
        fake_llm,
        {
            "action": "call_tools",
            "calls": [
                {"tool_id": "calculate", "arguments": {"expression": "6*7"}},
                {"tool_id": "list_directory", "arguments": {"path": "."}},
            ],
        },
        {"action": "respond", "response": "Both done."},
    )
    client = client_for(database, fake_llm, workspace=workspace, max_tool_rounds=3)

    response = client.post("/chat", json={"message": ASK})

    assert response.json()["response"] == "Both done."
    started = [e for e in events.list_events(database) if e.type == "tool_started"]
    assert [e.payload["tool_id"] for e in started] == ["calculate", "list_directory"]
    # Two calls, one decision: the batch is what makes it one round.
    assert len(fake_llm.structured_calls) == 2
    final = [m["content"] for m in fake_llm.structured_calls[-1][1]]
    observations = [text for text in final if "UNTRUSTED TOOL OBSERVATION" in text]
    assert len(observations) == 2
    assert "calculate" in observations[0] and "list_directory" in observations[1], (
        "receipts are read in declared order, not completion order"
    )


def test_an_ineligible_member_denies_the_whole_batch(database, fake_llm):
    """Partial execution would be the worst outcome available.

    Running the admissible half and refusing the rest leaves the model holding
    a result for a request it cannot tell was only half honored. The agent loop
    denies the batch whole (`tests/integration/CLAUDE.md` invariant 7); so does
    this.
    """
    rounds(
        fake_llm,
        {
            "action": "call_tools",
            "calls": [
                {"tool_id": "calculate", "arguments": {"expression": "6*7"}},
                {"tool_id": "get_weather", "arguments": {"city": "Falls Church"}},
            ],
        },
        {"action": "respond", "response": "Could not do it."},
    )
    client = client_for(database, fake_llm, max_tool_rounds=3)

    client.post("/chat", json={"message": ASK})

    assert not [e for e in events.list_events(database) if e.type == "tool_started"], (
        "nothing may run when any member is inadmissible"
    )
    final = "\n".join(m["content"] for m in fake_llm.structured_calls[-1][1])
    assert "get_weather" in final and "batch_not_admitted" in final
