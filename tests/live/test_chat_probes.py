"""Chat-surface probes against the running harness and the real model.

Three prompt defects reached production on 2026-08-09 with the offline suite
green every time: the clause selection that hid the task route, the model
writing tool calls as prose, and a completed task's answer being unreachable
from the follow-up turn. Each was found by hand within minutes of deploying,
and none could have been found offline — the fake LLM answers whatever it was
scripted to answer, so it can prove the loop is wired and never that the
wording lands.

These are ceremonies in the sense `tests/live/CLAUDE.md` means: they run
against the deployed harness with `-m live`, and a failure can mean the model
server is down. What makes them worth keeping is that each one is a defect
that actually shipped.

    .venv/bin/pytest -q -m live tests/live/test_chat_probes.py

Skips cleanly when the harness is unreachable or no token is set.
"""

from __future__ import annotations

import os

import httpx
import pytest

from harness.config import load

TIMEOUT = 240.0


@pytest.fixture(scope="module")
def chat():
    """POST /chat against the deployed harness, or skip."""
    settings = load()
    token = settings.server.bearer_token or os.environ.get("HARNESS_TOKEN", "")
    if not token:
        pytest.skip("HARNESS_TOKEN is not set; export it to run the chat probes")
    base = f"http://{settings.server.host}:{settings.server.port}"
    try:
        httpx.get(f"{base}/health", headers={"authorization": f"Bearer {token}"}, timeout=10.0)
    except httpx.HTTPError as error:  # pragma: no cover - environment dependent
        pytest.skip(f"harness unreachable at {base}: {error}")

    def post(message: str, session_id: str | None = None) -> dict:
        body: dict[str, object] = {"message": message}
        if session_id is not None:
            body["session_id"] = session_id
        response = httpx.post(
            f"{base}/chat",
            headers={"authorization": f"Bearer {token}"},
            json=body,
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        return response.json()

    return post


def test_a_local_question_is_answered_by_calling_a_tool(chat):
    """Shipped defect: the model wrote ```action blocks into its reply instead
    of using the structured channel. The turn committed, nothing ran, and the
    audit showed only `turn_committed`."""
    reply = chat("what time is it in UTC right now?")["response"]

    assert "```" not in reply, f"the model wrote a tool call as prose: {reply!r}"
    assert "2026" in reply or ":" in reply, f"no time in the answer: {reply!r}"


def test_two_tools_in_one_turn_are_sequenced_not_batched(chat):
    """Shipped defect: asked for two tools at once the model emitted two
    ```tool_use blocks as prose, because the control schema takes one
    `tool_id` per decision and offered no way to say "both"."""
    reply = chat("what time is it in UTC, and separately what is 17.5% of 3200?")["response"]

    assert "```" not in reply, f"the model batched calls into prose: {reply!r}"
    assert "560" in reply, f"the arithmetic never ran: {reply!r}"


def test_a_live_question_starts_a_task_and_never_deflects(chat):
    """Two shipped defects, one question.

    With the clauses selected rather than composed, the task route was never
    named and production answered "check a weather app" — the one sentence the
    wording exists to prevent.

    Then, once the turn began waiting for the task it started, the model
    reported the forecast its own task had just fetched while prefacing it with
    "I cannot check live weather data directly" — `AUTO_TASK_CLAUSE` asserted an
    incapacity that stops being true the moment the observation comes back.

    Whether the work lands inside the wait is deployment timing (26 s against a
    45 s wait on 2026-08-10), so the "still running" fallback is an acceptable
    answer here. A disclaimer never is.
    """
    body = chat("what is the weather in Barcelona right now?")

    assert body["task"] is not None, f"no task started: {body['response']!r}"
    assert body["task"]["goal"] == "what is the weather in Barcelona right now?"
    lowered = body["response"].lower()
    for deflection in ("weather app", "weather service", "check a website"):
        assert deflection not in lowered, f"deflected instead of acting: {body['response']!r}"
    for disclaimer in ("cannot check", "can't check", "cannot access", "retrieved context"):
        assert disclaimer not in lowered, f"disclaimed work it did: {body['response']!r}"


def test_a_question_the_model_knows_is_answered_without_starting_a_task(chat):
    """Shipped defect: "what is a B-tree index?" originated a durable task.

    Found 2026-08-17 while trialling vLLM. `AUTO_TASK_CLAUSE` named
    `start_task` by its literal schema spelling and described the default action
    only in prose, which primes the named token at the decision position: the
    margin between `respond` and `start` measured -0.125 nats on the real
    captured payload, a coin flip resolved by whichever quantization was serving.
    llama.cpp landed on `respond` and vLLM on `start_task` from the same prompt
    at temperature 0, so this was never engine-specific — it was undecided, and
    one engine was lucky. Naming `respond` too took the margin to +8.750.

    This probe is the pair to `test_a_live_question_starts_a_task_and_never_deflects`
    and must be read with it: a fix that suppressed origination entirely would
    pass this and fail that one. Both directions or neither.
    """
    body = chat("In one sentence, what is a B-tree index?")

    assert body["task"] is None, (
        f"originated a task for a question it can answer: {body['response']!r}"
    )
    lowered = body["response"].lower()
    assert "b-tree" in lowered or "b tree" in lowered, f"never answered: {body['response']!r}"
    for stall in ("started a task", "still running", "ask me again"):
        assert stall not in lowered, f"deferred instead of answering: {body['response']!r}"


@pytest.mark.skipif(
    not os.environ.get("NOUS_PROBE_SESSION"),
    reason="set NOUS_PROBE_SESSION to a session whose task has completed",
)
def test_a_finished_task_is_reported_on_the_next_turn(chat):
    """Shipped defect: a completed task's answer sat in `tasks.result` while
    the follow-up turn told the operator to check a weather app.

    Needs a session with a *completed* task, which cannot be manufactured
    inside a probe without waiting on the agent loop — pass one in.
    """
    reply = chat("tell me whenever you're ready", os.environ["NOUS_PROBE_SESSION"])["response"]

    lowered = reply.lower()
    assert "can't" not in lowered and "cannot" not in lowered, reply
    for deflection in ("weather app", "weather service", "check a website"):
        assert deflection not in lowered, reply
