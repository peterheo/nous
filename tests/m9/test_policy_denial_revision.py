"""Policy denials revise the plan instead of striking the task dead.

Recorded in DECISIONS.md (2026-07-24): `tool_not_allowed` and
`host_not_allowed` are deterministic policy outcomes — retrying can never
succeed — so a policy denial landing at two consecutive failures triggers a
plan revision while `max_plan_revisions` lasts (the first strike leaves room
for self-correction inside the step), and a committed revision resets the
consecutive-failure streak. Fetch steps that plan `web_fetch` also carry the
ratified content-fetch fallback tool so the mid-step model has a legal move
for arbitrary pages.
"""

from __future__ import annotations

import pytest

from harness.agent import plan
from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import db, events, tasks
from harness.tools.builtin import build_registry
from harness.tools.external import register_external_tools
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry, ToolSpec

SEARCH_HOST = "search.example"
REMINDER_HOST = "reminders.example"


def _external_registry() -> ToolRegistry:
    registry = build_registry(
        write_file_max_bytes=262144,
        allowed_hosts=(SEARCH_HOST, REMINDER_HOST),
    )
    register_external_tools(registry, search_host=SEARCH_HOST, reminder_host=REMINDER_HOST)
    return registry


def _register_firecrawl(registry: ToolRegistry) -> None:
    registry.register_dynamic(
        "firecrawl",
        ToolSpec(
            tool_id="mcp.firecrawl.scrape",
            description="Fetch one web page as markdown.",
            input_schema={
                "type": "object",
                "required": ["url"],
                "additionalProperties": False,
                "properties": {"url": {"type": "string", "maxLength": 8192}},
            },
            handler=lambda _workspace, _arguments: None,
            receipt_class="transactional",
            side_effect_level="external",
            provider="MCP server firecrawl",
            hosts=("127.0.0.1",),
            data_categories=("requested URL",),
            mcp_server_id="server_firecrawl",
            mcp_tool_name="scrape",
        ),
    )


def _register_exa(registry: ToolRegistry) -> None:
    registry.register_dynamic(
        "exa",
        ToolSpec(
            tool_id="mcp.exa.get_contents",
            description="Fetch the contents of one or more URLs.",
            input_schema={
                "type": "object",
                "required": ["urls"],
                "additionalProperties": False,
                "properties": {"urls": {"type": "array", "items": {"type": "string"}}},
            },
            handler=lambda _workspace, _arguments: None,
            receipt_class="transactional",
            side_effect_level="external",
            provider="MCP server exa",
            hosts=("api.exa.ai",),
            data_categories=("requested URL",),
            mcp_server_id="server_exa",
            mcp_tool_name="get_contents",
        ),
    )


def _fetch_plan(tools: list[str]) -> dict:
    return {
        "steps": [
            {
                "description": "Fetch the article content",
                "tools": tools,
                "completion_criteria": [
                    {
                        "text": "Fetch succeeded",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            }
        ]
    }


def _time_plan() -> dict:
    return {
        "steps": [
            {
                "description": "Get the current time",
                "tools": ["get_current_time"],
                "completion_criteria": [
                    {
                        "text": "A timestamp was returned",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            }
        ]
    }


@pytest.fixture
def database(tmp_path):
    value = db.Database(tmp_path / "harness.db")
    db.initialize(value)
    return value


def test_web_fetch_description_names_the_allowlisted_hosts():
    registry = _external_registry()
    description = registry.get("web_fetch").description
    assert SEARCH_HOST in description
    assert REMINDER_HOST in description
    assert "cannot fetch" in description


def test_fetch_step_gains_registered_fallback_tool():
    registry = _external_registry()
    _register_firecrawl(registry)
    steps = _fetch_plan(["web_fetch"])["steps"]
    plan.augment_fetch_steps(
        steps, registry=registry, allowed_tools={"web_fetch", "mcp.firecrawl.scrape"}
    )
    assert steps[0]["tools"] == ["web_fetch", "mcp.firecrawl.scrape"]


def test_fetch_step_gains_exa_when_firecrawl_is_withdrawn():
    """The production state on 2026-07-27: firecrawl disabled, exa still live.

    A one-element fallback tuple left `web_fetch` steps with no legal move once
    the firecrawl backend died, so every fetch step burned the revision budget
    on `host_not_allowed` (task_0bc8c304). A second registered fallback keeps
    the augmentation working when the first backend is gone.
    """
    registry = _external_registry()
    _register_exa(registry)
    steps = _fetch_plan(["web_fetch"])["steps"]
    plan.augment_fetch_steps(
        steps, registry=registry, allowed_tools={"web_fetch", "mcp.exa.get_contents"}
    )
    assert steps[0]["tools"] == ["web_fetch", "mcp.exa.get_contents"]


def test_fetch_step_gains_every_registered_fallback_in_order():
    registry = _external_registry()
    _register_firecrawl(registry)
    _register_exa(registry)
    steps = _fetch_plan(["web_fetch"])["steps"]
    plan.augment_fetch_steps(
        steps,
        registry=registry,
        allowed_tools={"web_fetch", "mcp.firecrawl.scrape", "mcp.exa.get_contents"},
    )
    assert steps[0]["tools"] == ["web_fetch", "mcp.firecrawl.scrape", "mcp.exa.get_contents"]


def test_search_step_gains_every_registered_content_fallback_in_order():
    """A model that outgrows snippets must have a legal fetch move in the same step."""
    registry = _external_registry()
    _register_firecrawl(registry)
    _register_exa(registry)
    steps = _fetch_plan(["web_search"])["steps"]

    plan.augment_fetch_steps(
        steps,
        registry=registry,
        allowed_tools={"web_search", "mcp.firecrawl.scrape", "mcp.exa.get_contents"},
    )

    assert steps[0]["tools"] == ["web_search", "mcp.firecrawl.scrape", "mcp.exa.get_contents"]


def test_search_step_does_not_duplicate_an_explicit_later_fetch_stage():
    """Keep heterogeneous receipts in separate steps when the planner already did."""
    registry = _external_registry()
    _register_firecrawl(registry)
    _register_exa(registry)
    steps = [
        *_fetch_plan(["web_search"])["steps"],
        *_fetch_plan(["mcp.firecrawl.scrape", "mcp.exa.get_contents"])["steps"],
    ]

    plan.augment_fetch_steps(
        steps,
        registry=registry,
        allowed_tools={"web_search", "mcp.firecrawl.scrape", "mcp.exa.get_contents"},
    )

    assert steps[0]["tools"] == ["web_search"]
    assert steps[1]["tools"] == ["mcp.firecrawl.scrape", "mcp.exa.get_contents"]


def test_content_fetch_stage_gains_the_other_registered_backend():
    registry = _external_registry()
    _register_firecrawl(registry)
    _register_exa(registry)
    steps = _fetch_plan(["mcp.firecrawl.scrape"])["steps"]

    plan.augment_fetch_steps(
        steps,
        registry=registry,
        allowed_tools={"mcp.firecrawl.scrape", "mcp.exa.get_contents"},
    )

    assert steps[0]["tools"] == ["mcp.firecrawl.scrape", "mcp.exa.get_contents"]


def test_augmented_content_fetch_criteria_accept_either_receipt_shape():
    """A Firecrawl criterion must remain satisfiable when Exa is the fallback."""
    registry = _external_registry()
    _register_firecrawl(registry)
    _register_exa(registry)
    steps = [
        {
            "description": "Fetch the forecast content",
            "tools": ["mcp.firecrawl.scrape"],
            "completion_criteria": [
                {
                    "text": "Forecast page content was returned.",
                    "verification": "observational",
                    "evidence": "latest.output.mcp_result.markdown",
                }
            ],
        }
    ]

    plan.augment_fetch_steps(
        steps,
        registry=registry,
        allowed_tools={"mcp.firecrawl.scrape", "mcp.exa.get_contents"},
    )

    assert steps[0]["tools"] == ["mcp.firecrawl.scrape", "mcp.exa.get_contents"]
    assert [criterion["evidence"] for criterion in steps[0]["completion_criteria"]] == [
        "latest.output",
        "latest.ok",
    ]


def test_fetch_step_fallback_is_not_duplicated():
    registry = _external_registry()
    _register_firecrawl(registry)
    steps = _fetch_plan(["mcp.firecrawl.scrape", "web_fetch"])["steps"]
    plan.augment_fetch_steps(
        steps, registry=registry, allowed_tools={"web_fetch", "mcp.firecrawl.scrape"}
    )
    assert steps[0]["tools"] == ["mcp.firecrawl.scrape", "web_fetch"]


def test_fetch_step_unchanged_when_fallback_unregistered_or_disallowed():
    registry = _external_registry()
    steps = _fetch_plan(["web_fetch"])["steps"]
    plan.augment_fetch_steps(steps, registry=registry, allowed_tools={"web_fetch"})
    assert steps[0]["tools"] == ["web_fetch"]

    _register_firecrawl(registry)
    plan.augment_fetch_steps(steps, registry=registry, allowed_tools={"web_fetch"})
    assert steps[0]["tools"] == ["web_fetch"]


@pytest.mark.asyncio
async def test_committed_plan_carries_fetch_fallback(database, tmp_path):
    registry = _external_registry()
    _register_firecrawl(registry)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = ToolGateway(database, registry, workspace)
    fake = FakeLLM()
    fake.queue_structured(PLAN_SCHEMA_NAME, _fetch_plan(["web_fetch"]))
    task = tasks.create(
        database,
        goal="What are the latest updates on Claude Opus 5?",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    await run_iteration(
        database,
        fake,
        registry,
        gateway,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id="trace_deadbeef",
    )
    committed = tasks.get(database, task.task_id)
    step = tasks.get_steps(database, committed.plan_id)[0]
    assert "mcp.firecrawl.scrape" in step.tools


@pytest.mark.asyncio
async def test_host_not_allowed_denial_revises_plan_and_resets_streak(database, tmp_path):
    registry = _external_registry()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = ToolGateway(database, registry, workspace)
    fake = FakeLLM()
    fake.add_structured_sequence(PLAN_SCHEMA_NAME, [_fetch_plan(["web_fetch"]), _time_plan()])
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [
            {
                "decision": "call_tool",
                "tool_id": "web_fetch",
                "arguments": {"url": "https://blog.example/claude-opus-5"},
            },
            {
                "decision": "call_tool",
                "tool_id": "web_fetch",
                "arguments": {"url": "https://news.example/opus-5-launch"},
            },
        ],
    )
    task = tasks.create(
        database,
        goal="What are the latest updates on Claude Opus 5?",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    for _ in range(3):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_deadbeef",
        )

    revised = tasks.get(database, task.task_id)
    assert revised.status == "running"
    assert revised.spent["revisions"] == 1
    assert revised.spent["consecutive_failures"] == 0
    assert revised.spent["failures"] == 2
    listed = events.list_events(database)
    denials = [event for event in listed if event.type == "action_denied"]
    assert len(denials) == 2
    assert denials[0].payload == {"reason": "host_not_allowed", "tool_id": "web_fetch"}
    assert any(event.type == "plan_revised" for event in listed)
    step = tasks.get_steps(database, revised.plan_id)[0]
    assert step.tools == ["get_current_time"]


@pytest.mark.asyncio
async def test_tool_not_allowed_denial_revises_plan_and_resets_streak(database, tmp_path):
    registry = build_registry(write_file_max_bytes=262144)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = ToolGateway(database, registry, workspace)
    fake = FakeLLM()
    fake.add_structured_sequence(PLAN_SCHEMA_NAME, [_time_plan(), _time_plan()])
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [
            {
                "decision": "call_tool",
                "tool_id": "list_directory",
                "arguments": {"path": "."},
            },
            {
                "decision": "call_tool",
                "tool_id": "read_file",
                "arguments": {"path": "note.txt"},
            },
        ],
    )
    task = tasks.create(
        database,
        goal="Get the current time",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    for _ in range(3):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_deadbeef",
        )

    revised = tasks.get(database, task.task_id)
    assert revised.status == "running"
    assert revised.spent["revisions"] == 1
    assert revised.spent["consecutive_failures"] == 0
    listed = events.list_events(database)
    denials = [event for event in listed if event.type == "action_denied"]
    assert [denial.payload["reason"] for denial in denials] == [
        "tool_not_allowed",
        "tool_not_allowed",
    ]
    assert any(event.type == "plan_revised" for event in listed)


@pytest.mark.asyncio
async def test_policy_denial_with_exhausted_revisions_still_strikes(database, tmp_path):
    registry = build_registry(write_file_max_bytes=262144)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = ToolGateway(database, registry, workspace)
    fake = FakeLLM()
    fake.queue_structured(PLAN_SCHEMA_NAME, _time_plan())
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [
            {"decision": "call_tool", "tool_id": "list_directory", "arguments": {"path": "."}},
            {"decision": "call_tool", "tool_id": "list_directory", "arguments": {"path": ".."}},
        ],
    )
    budgets = AgentSettings(max_plan_revisions=0).budget_snapshot()
    task = tasks.create(
        database,
        goal="Get the current time",
        budgets=budgets,
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    for _ in range(3):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_deadbeef",
        )

    current = tasks.get(database, task.task_id)
    assert current.spent["revisions"] == 0
    assert current.spent["consecutive_failures"] == 2
    assert not any(event.type == "plan_revised" for event in events.list_events(database))


def test_plan_instruction_documents_mcp_receipt_nesting():
    # MCP receipts nest their payload under output.mcp_result, so a planner told
    # only about latest.output.<field> writes paths like latest.output.events
    # that can never resolve — the step then cannot be completed however often
    # its tool succeeds (live failure, task_a17c213c, 2026-07-25).
    instruction = plan.build_plan_instruction(["mcp.gcal.list_events"])
    assert "output.mcp_result" in instruction
    assert "latest.output.mcp_result.results" in instruction
