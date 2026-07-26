from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from harness.api.app import (
    CONTROL_SCHEMA_NAME,
    NO_TOOLS_CLAUSE,
    SYSTEM_PROMPT,
    TOOLS_OFFERED_CLAUSE,
    create_app,
)
from harness.config import ContextSettings, Settings, WorkspaceSettings
from harness.context.assemble import ContextItem, assemble
from harness.llm.fake import FakeLLM
from harness.router.rules import decide
from harness.store import db, events
from harness.temporal import clock_snapshot, grounding_block, relative_calendar_year_error
from harness.tools.builtin import (
    add_duration,
    build_registry,
    calculate,
    file_info,
    get_current_time,
    list_directory,
    next_occurrence,
    read_file,
    search_files,
)
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry, ToolSpec, check_cancelled


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    return database


def test_context_block_order_is_byte_exact():
    messages = assemble(
        settings=ContextSettings(total_budget=1_000, current_request_reserved=0),
        system_prompt="SYSTEM",
        tool_schemas=[{"tool_id": "read_file", "input_schema": {"type": "object"}}],
        core_memory=ContextItem("core_memory", "core_v1", "CORE"),
        session_summary=ContextItem("session_summary", "sum_1", "SUMMARY"),
        recent_turns=[
            {"role": "user", "content": "OLD USER"},
            {"role": "assistant", "content": "OLD ASSISTANT"},
        ],
        retrieved_memories=[ContextItem("retrieved_memory", "mem_1", "MEMORY")],
        current_request="CURRENT",
    )

    assert messages == [
        {
            "role": "system",
            "content": (
                'SYSTEM\n\n[TOOL SCHEMAS]\n[{"input_schema":{"type":"object"},"tool_id":"read_file"}]'
                "\n\n[CORE MEMORY trust=pinned_core source_id=core_v1]\nCORE"
                "\n\n[SESSION SUMMARY trust=session_summary source_id=sum_1]\nSUMMARY"
            ),
        },
        {"role": "user", "content": "OLD USER"},
        {"role": "assistant", "content": "OLD ASSISTANT"},
        {
            "role": "user",
            "content": "[RETRIEVED MEMORY trust=retrieved_memory source_id=mem_1]\nMEMORY",
        },
        {"role": "user", "content": "CURRENT"},
    ]
    assert "\n\n".join(message["content"] for message in messages) == (
        'SYSTEM\n\n[TOOL SCHEMAS]\n[{"input_schema":{"type":"object"},"tool_id":"read_file"}]'
        "\n\n[CORE MEMORY trust=pinned_core source_id=core_v1]\nCORE"
        "\n\n[SESSION SUMMARY trust=session_summary source_id=sum_1]\nSUMMARY"
        "\n\nOLD USER\n\nOLD ASSISTANT"
        "\n\n[RETRIEVED MEMORY trust=retrieved_memory source_id=mem_1]\nMEMORY"
        "\n\nCURRENT"
    )


def test_assembled_context_is_template_safe():
    # The deployed Qwen3.6 chat template silently drops every system message
    # after the first two; llama.cpp offers no error. The harness therefore
    # guarantees exactly one system message, at index 0, and carries per-turn
    # context blocks in user-role messages the template must render.
    messages = assemble(
        settings=ContextSettings(total_budget=10_000, current_request_reserved=0),
        system_prompt="SYSTEM",
        core_memory=ContextItem("core_memory", "core_v1", "CORE"),
        session_summary=ContextItem("session_summary", "sum_1", "SUMMARY"),
        recent_turns=[
            {"role": "user", "content": "OLD USER"},
            {"role": "assistant", "content": "OLD ASSISTANT"},
        ],
        retrieved_memories=[
            ContextItem("retrieved_memory", "mem_1", "FIRST"),
            ContextItem("retrieved_memory", "mem_2", "SECOND"),
        ],
        tool_observations=[ContextItem("tool_observation", "tool_1", "OBSERVED")],
        current_request="CURRENT",
    )

    assert messages[0]["role"] == "system"
    assert sum(message["role"] == "system" for message in messages) == 1
    bundle = messages[-2]
    assert bundle["role"] == "user"
    assert bundle["content"].startswith("[RETRIEVED MEMORY")
    for sentinel in ("FIRST", "SECOND", "OBSERVED"):
        assert sentinel in bundle["content"]


def test_overflow_drops_low_priority_blocks_and_never_current_request():
    settings = ContextSettings(
        total_budget=38,
        core_memory=100,
        session_summary=100,
        recent_turns=100,
        retrieval=100,
        current_request_reserved=1,
    )
    current = "X" * 80

    messages = assemble(
        settings=settings,
        system_prompt="S",
        core_memory=ContextItem("core_memory", "core", "C" * 16),
        session_summary=ContextItem("session_summary", "sum", "S" * 16),
        recent_turns=[{"role": "user", "content": "T" * 16}],
        retrieved_memories=[ContextItem("retrieved_memory", "mem", "R" * 16)],
        current_request=current,
    )

    contents = [message["content"] for message in messages]
    assert messages[-1] == {"role": "user", "content": current}
    assert not any("SESSION SUMMARY" in content for content in contents)
    assert not any("RETRIEVED MEMORY" in content for content in contents)
    assert not any(content == "T" * 16 for content in contents)
    assert any("CORE MEMORY" in content for content in contents)


def test_overflow_keeps_history_a_contiguous_newest_suffix():
    # Fixed cost: system "S" (1 token) + reserved request (20 tokens) = 21.
    # Available for turns: 25 - 21 = 4 tokens. Newest turn (2 tokens) fits;
    # the middle turn (10 tokens) does not, so the oldest turn (2 tokens)
    # must ALSO be dropped rather than bridge the gap.
    settings = ContextSettings(
        total_budget=25,
        recent_turns=100,
        current_request_reserved=1,
    )
    oldest = {"role": "user", "content": "A" * 8}
    middle = {"role": "assistant", "content": "B" * 40}
    newest = {"role": "user", "content": "C" * 8}

    messages = assemble(
        settings=settings,
        system_prompt="S",
        recent_turns=[oldest, middle, newest],
        current_request="X" * 80,
    )

    assert messages == [
        {"role": "system", "content": "S"},
        newest,
        {"role": "user", "content": "X" * 80},
    ]


def test_router_is_rules_only_and_offers_tools_only_for_file_requests():
    greeting = decide("hello there", None)
    assert greeting.use_retrieval is False
    assert greeting.candidate_tools == []
    assert greeting.retrieval_queries == []

    factual = decide("What city hosts the marathon?", None)
    assert factual.use_retrieval is True
    assert factual.candidate_tools == []
    assert factual.retrieval_queries == ["What city hosts the marathon?"]

    assertion = decide("My employer is Capital One.", None)
    assert assertion.use_retrieval is False
    assert assertion.retrieval_queries == []

    file_request = decide("Read notes/today.txt", None)
    assert file_request.candidate_tools == ["read_file"]

    search_request = decide("Search files for release_date", None)
    assert search_request.candidate_tools == ["search_files"]


def test_tool_clause_matches_the_offer(database, tmp_path):
    # With no offered tools the prompt must demand a plain refusal instead of
    # the structured-action instruction — the unconditional wording made the
    # model emit fake "Action:" blocks for capabilities that do not exist.
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "note.txt").write_text("content", encoding="utf-8")
    settings = Settings(workspace=WorkspaceSettings(root=workspace))
    fake = FakeLLM()
    fake.add_chat("Please set a reminder for tomorrow", "I cannot set reminders yet.")
    fake.add_structured(CONTROL_SCHEMA_NAME, {"action": "respond", "response": "done"})
    client = TestClient(create_app(settings=settings, database=database, llm=fake))

    no_tools = client.post(
        "/chat", json={"session_id": None, "message": "Please set a reminder for tomorrow"}
    )
    offered = client.post("/chat", json={"session_id": None, "message": "Read note.txt for me"})

    assert no_tools.status_code == 200
    plain_prompt = fake.chat_calls[0][0]["content"]
    assert plain_prompt.startswith(
        f"{SYSTEM_PROMPT}\n{NO_TOOLS_CLAUSE}\n\n[CURRENT TIME trust=runtime_clock"
    )

    assert offered.status_code == 200
    control_prompt = fake.structured_calls[0][1][0]["content"]
    assert TOOLS_OFFERED_CLAUSE in control_prompt
    assert NO_TOOLS_CLAUSE not in control_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd"])
async def test_path_escape_is_denied_and_audited(database, tmp_path, path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = ToolGateway(database, build_registry(), workspace)

    result = await gateway.execute(
        "read_file",
        {"path": path},
        allowed_tools={"read_file"},
        trace_id="trace_deadbeef",
        session_id=None,
    )

    assert result.ok is False
    assert result.error == "path_denied"
    denied = [event for event in events.list_events(database) if event.type == "tool_denied"]
    assert len(denied) == 1
    assert denied[0].payload == {"reason": "path_denied", "tool_id": "read_file"}


@pytest.mark.asyncio
async def test_symlink_escape_is_denied_and_audited(database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (workspace / "link.txt").symlink_to(outside)
    gateway = ToolGateway(database, build_registry(), workspace)

    result = await gateway.execute(
        "read_file",
        {"path": "link.txt"},
        allowed_tools={"read_file"},
        trace_id="trace_deadbeef",
        session_id=None,
    )

    assert result.ok is False
    assert result.error == "path_denied"
    assert [event.type for event in events.list_events(database)] == ["tool_denied"]


@pytest.mark.asyncio
async def test_tool_output_is_capped(database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "large.txt").write_bytes(b"x" * 250_000)
    gateway = ToolGateway(database, build_registry(), workspace)

    result = await gateway.execute(
        "read_file",
        {"path": "large.txt"},
        allowed_tools={"read_file"},
        trace_id="trace_deadbeef",
        session_id=None,
    )

    assert result.ok is True
    assert result.truncated is True
    assert len(json.dumps(result.output).encode()) <= 200_000


def test_chat_executes_at_most_one_tool_round(database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "note.txt").write_text("OBSERVED CONTENT", encoding="utf-8")
    settings = Settings(workspace=WorkspaceSettings(root=workspace))
    fake = FakeLLM()
    fake.add_structured(
        CONTROL_SCHEMA_NAME,
        {"action": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}},
    )
    fake.add_chat("Read note.txt for me", "final answer")
    client = TestClient(create_app(settings=settings, database=database, llm=fake))

    response = client.post("/chat", json={"session_id": None, "message": "Read note.txt for me"})

    assert response.status_code == 200
    assert response.json()["response"] == "final answer"
    assert len(fake.structured_calls) == 1
    assert len(fake.chat_calls) == 1
    final_messages = fake.chat_calls[0]
    assert final_messages[-2]["role"] == "user"
    assert final_messages[-2]["content"].startswith("[UNTRUSTED TOOL OBSERVATION")
    assert "OBSERVED CONTENT" in final_messages[-2]["content"]
    assert final_messages[-1] == {"role": "user", "content": "Read note.txt for me"}
    completed = [event for event in events.list_events(database) if event.type == "tool_completed"]
    assert len(completed) == 1


def test_unoffered_tool_is_denied_but_model_gets_observation(database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(workspace=WorkspaceSettings(root=workspace))
    fake = FakeLLM()
    fake.add_structured(
        CONTROL_SCHEMA_NAME,
        {"action": "call_tool", "tool_id": "search_files", "arguments": {"pattern": "x"}},
    )
    fake.add_chat("Read note.txt for me", "I cannot do that")
    client = TestClient(create_app(settings=settings, database=database, llm=fake))

    response = client.post("/chat", json={"session_id": None, "message": "Read note.txt for me"})

    assert response.status_code == 200
    assert response.json()["response"] == "I cannot do that"
    assert [event.type for event in events.list_events(database)] == [
        "tool_denied",
        "turn_committed",
    ]


def test_search_files_does_not_follow_directory_symlinks(tmp_path):
    # Containment relies on pathlib's rglob NOT descending into symlinked
    # directories (the default in every supported Python). This pins that
    # behavior so an interpreter or stdlib change fails loudly here instead
    # of silently reading outside the workspace.
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("needle secret", encoding="utf-8")
    (workspace / "inside.txt").write_text("needle inside", encoding="utf-8")
    (workspace / "sneaky").symlink_to(outside)

    result = search_files(workspace, {"pattern": "needle"})

    assert result == {"matches": [{"path": "inside.txt", "line": 1, "text": "needle inside"}]}


def test_read_file_rejects_oversized_input_before_loading_it(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "large.txt").write_bytes(b"x" * 1_000_001)

    with pytest.raises(ValueError, match="file_too_large"):
        read_file(workspace, {"path": "large.txt"})


@pytest.mark.asyncio
async def test_local_tool_timeout_signals_worker_thread_to_stop(database, tmp_path):
    started = threading.Event()
    stopped = threading.Event()

    def cancellable(_workspace, _arguments):
        started.set()
        try:
            while True:
                check_cancelled()
                time.sleep(0.001)
        finally:
            stopped.set()

    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            tool_id="cancellable",
            description="test",
            input_schema={"type": "object", "additionalProperties": False},
            handler=cancellable,
            timeout_s=0.01,
        )
    )
    gateway = ToolGateway(database, registry, tmp_path)

    result = await gateway.execute(
        "cancellable",
        {},
        allowed_tools={"cancellable"},
        trace_id="trace_cancel",
        session_id=None,
    )

    assert started.is_set()
    assert result.error == "timeout"
    assert stopped.wait(0.5)


def test_search_files_is_workspace_rooted(database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.txt").write_text("needle here", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("needle outside", encoding="utf-8")
    settings = Settings(workspace=WorkspaceSettings(root=Path(workspace)))
    fake = FakeLLM()
    fake.add_structured(
        CONTROL_SCHEMA_NAME,
        {"action": "call_tool", "tool_id": "search_files", "arguments": {"pattern": "needle"}},
    )
    fake.add_chat("Search files for needle", "found it")
    client = TestClient(create_app(settings=settings, database=database, llm=fake))

    response = client.post("/chat", json={"session_id": None, "message": "Search files for needle"})

    assert response.status_code == 200
    observation = fake.chat_calls[0][-2]["content"]
    assert "a.txt" in observation
    assert "outside.txt" not in observation
    assert SYSTEM_PROMPT in fake.structured_calls[0][1][0]["content"]


def test_basic_local_tools_are_registered_and_bounded(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "notes").mkdir()
    (workspace / "notes" / "today.txt").write_text("hello", encoding="utf-8")
    (workspace / "link").symlink_to(tmp_path)

    registry = build_registry()

    assert registry.tool_ids() == [
        "add_duration",
        "calculate",
        "file_info",
        "get_current_time",
        "list_directory",
        "next_occurrence",
        "read_file",
        "search_files",
    ]
    assert list_directory(workspace, {"path": "."}) == {
        "path": ".",
        "entries": [
            {"name": "link", "path": "link", "type": "symlink", "size_bytes": None},
            {"name": "notes", "path": "notes", "type": "directory", "size_bytes": None},
        ],
    }
    info = file_info(workspace, {"path": "notes/today.txt"})
    assert info["exists"] is True
    assert info["type"] == "file"
    assert info["size_bytes"] == 5
    assert calculate(workspace, {"expression": "(12 + 3) * 4"})["result"] == 60
    assert (
        add_duration(
            workspace,
            {"timestamp": "2026-07-17T14:44:40+00:00", "amount": 3, "unit": "minutes"},
        )["iso8601"]
        == "2026-07-17T14:47:40+00:00"
    )


@pytest.mark.parametrize(
    "expression",
    ["__import__('os').getcwd()", "open('secret')", "2 ** 100", "[1, 2, 3]"],
)
def test_calculate_rejects_code_and_unbounded_work(tmp_path, expression):
    with pytest.raises((SyntaxError, ValueError)):
        calculate(tmp_path, {"expression": expression})


@pytest.mark.parametrize(
    "arguments",
    [
        {"timestamp": "2026-07-17T14:44:40", "amount": 3, "unit": "minutes"},
        {"timestamp": "not-a-time", "amount": 3, "unit": "minutes"},
        {"timestamp": "2026-07-17T14:44:40Z", "amount": 366, "unit": "days"},
    ],
)
def test_add_duration_requires_aware_bounded_timestamp(tmp_path, arguments):
    with pytest.raises(ValueError):
        add_duration(tmp_path, arguments)


def test_time_tools_report_the_weekday(tmp_path):
    current = get_current_time(tmp_path, {"zone": "UTC"})
    assert current["weekday"] == datetime.fromisoformat(current["iso8601"]).strftime("%A")
    shifted = add_duration(
        tmp_path, {"timestamp": "2026-07-17T14:44:40+00:00", "amount": 5, "unit": "days"}
    )
    assert shifted["weekday"] == "Wednesday"


def test_runtime_clock_grounding_pins_local_date_weekday_year_and_zone(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    now = datetime(2026, 7, 22, 1, 30, tzinfo=UTC)

    snapshot = clock_snapshot(now=now)
    block = grounding_block(now=now)

    assert snapshot == {
        "date": "2026-07-21",
        "iso8601": "2026-07-21T21:30:00-04:00",
        "timezone": "America/New_York",
        "utc_iso8601": "2026-07-22T01:30:00Z",
        "utc_offset": "-0400",
        "weekday": "Tuesday",
    }
    assert '"date":"2026-07-21"' in block
    assert "sole meaning of now, today, tomorrow, relative weekdays, and the current year" in block
    assert "never guess a year" in block


def test_relative_calendar_year_guard_rejects_the_live_stale_year(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    now = datetime(2026, 7, 21, 16, 0, tzinfo=UTC)
    wrong_range = {
        "time_min": "2025-07-28T00:00:00Z",
        "time_max": "2025-07-29T00:00:00Z",
    }

    assert (
        relative_calendar_year_error(
            wrong_range,
            goals=[
                "Schedule my psychiatrist appointment next Tuesday at 4:45 PM",
                "You spelled his name wrong",
            ],
            now=now,
        )
        == "relative_calendar_year_mismatch"
    )
    assert (
        relative_calendar_year_error(
            {
                "time_min": "2026-07-28T00:00:00-04:00",
                "time_max": "2026-07-29T00:00:00-04:00",
            },
            goals=["Schedule it next Tuesday"],
            now=now,
        )
        is None
    )
    # An explicit historical year is user authority, not a stale model guess.
    assert (
        relative_calendar_year_error(
            wrong_range,
            goals=["Show me my appointments from July 2025"],
            now=now,
        )
        is None
    )


def test_next_occurrence_resolves_weekday_and_wall_clock_time(tmp_path):
    # The live failure base: Friday 2026-07-17 17:40 local, target "next Friday at 2pm".
    base = "2026-07-17T17:40:13.989524-04:00"
    result = next_occurrence(tmp_path, {"timestamp": base, "time": "14:00", "weekday": "Friday"})
    assert result["iso8601"] == "2026-07-24T14:00:00-04:00"
    assert result["weekday"] == "Friday"

    later_today = next_occurrence(
        tmp_path, {"timestamp": base, "time": "18:00", "weekday": "Friday"}
    )
    assert later_today["iso8601"] == "2026-07-17T18:00:00-04:00"

    tomorrow = next_occurrence(tmp_path, {"timestamp": base, "time": "09:00"})
    assert tomorrow["iso8601"] == "2026-07-18T09:00:00-04:00"
    assert tomorrow["weekday"] == "Saturday"

    with_seconds = next_occurrence(tmp_path, {"timestamp": base, "time": "18:00:30"})
    assert with_seconds["iso8601"] == "2026-07-17T18:00:30-04:00"


def test_next_occurrence_retains_wall_time_across_daylight_saving_change(tmp_path):
    result = next_occurrence(
        tmp_path,
        {
            "timestamp": "2026-10-30T12:00:00-04:00",
            "time": "09:00",
            "weekday": "Monday",
            "timezone": "America/New_York",
        },
    )

    assert result["iso8601"] == "2026-11-02T09:00:00-05:00"
    assert result["timezone"] == "America/New_York"


def test_next_occurrence_normalizes_nonexistent_time_and_chooses_first_fold(tmp_path):
    spring = next_occurrence(
        tmp_path,
        {
            "timestamp": "2026-03-07T12:00:00-05:00",
            "time": "02:30",
            "timezone": "America/New_York",
        },
    )
    fall = next_occurrence(
        tmp_path,
        {
            "timestamp": "2026-10-31T12:00:00-04:00",
            "time": "01:30",
            "timezone": "America/New_York",
        },
    )

    assert spring["iso8601"] == "2026-03-08T03:30:00-04:00"
    assert fall["iso8601"] == "2026-11-01T01:30:00-04:00"


@pytest.mark.parametrize(
    "arguments",
    [
        {"timestamp": "2026-07-17T14:44:40", "time": "14:00"},
        {"timestamp": "not-a-time", "time": "14:00"},
        {"timestamp": "2026-07-17T14:44:40Z", "time": "2pm"},
        {"timestamp": "2026-07-17T14:44:40Z", "time": "25:00"},
        {"timestamp": "2026-07-17T14:44:40Z", "time": "14:00", "weekday": "Fridays"},
    ],
)
def test_next_occurrence_rejects_invalid_inputs(tmp_path, arguments):
    with pytest.raises(ValueError):
        next_occurrence(tmp_path, arguments)


@pytest.mark.asyncio
async def test_list_directory_reuses_workspace_escape_policy(database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = ToolGateway(database, build_registry(), workspace)

    result = await gateway.execute(
        "list_directory",
        {"path": ".."},
        allowed_tools={"list_directory"},
        trace_id="trace_deadbeef",
        session_id=None,
    )

    assert result.ok is False
    assert result.error == "path_denied"
