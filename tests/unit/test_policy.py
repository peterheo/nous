"""Tool registration policy (invariant 7).

The gateway can only execute what the registry holds, so a registry that
accepts an unsafe combination has already lost the argument. This is the
security-critical file where §11's 1 happy : 5–10 denial ratio applies.

One function over budget (17 -> 18): `test_a_goal_text_gate_matches_a_goal_
with_trailing_punctuation` moved here from `tests/security/
test_capability_escalation.py` (2026-09-22) because `plan.allowed_tool_ids`'s
reminder gate is a pure text-offer policy with no adversarial channel, and
this is the file that already owns what a registered tool is offered for.
The write_file gate's own trailing-punctuation fix (2026-09-23) folds into
this same function rather than adding a second one — same assertion shape,
same `allowed_tool_ids` entry point.
"""

from __future__ import annotations

import pytest

from harness.agent.plan import allowed_tool_ids
from harness.tools.builtin import build_registry
from harness.tools.external import register_external_tools
from harness.tools.registry import ToolRegistrationError, ToolRegistry, ToolSpec

GENERATED_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "event_id": {
            "type": "string",
            "format": "base32hex_id",
            "x-nous-generated": "idempotency-sha256-hex-32",
        },
    },
    "required": ["title", "event_id"],
}


def spec(**kwargs) -> ToolSpec:
    kwargs.setdefault("tool_id", "sample_tool")
    kwargs.setdefault("description", "A sample tool")
    kwargs.setdefault("input_schema", {"type": "object", "properties": {}})
    kwargs.setdefault("handler", lambda *_: {"ok": True})
    return ToolSpec(**kwargs)


def external(**kwargs) -> ToolSpec:
    kwargs.setdefault("side_effect_level", "external")
    kwargs.setdefault("provider", "example")
    kwargs.setdefault("hosts", ("api.example.test",))
    kwargs.setdefault("data_categories", ("query",))
    return spec(**kwargs)


@pytest.fixture
def registry() -> ToolRegistry:
    return ToolRegistry(allowed_hosts={"api.example.test"})


# --------------------------------------------------------------------------
# Namespace closure
# --------------------------------------------------------------------------


def test_the_mcp_namespace_is_reserved_and_dynamic_tools_must_prove_identity(registry):
    """If a builtin could register as ``mcp.*``, every MCP-scoped rule
    downstream would be bypassable by naming."""
    with pytest.raises(ToolRegistrationError, match="reserved mcp namespace"):
        registry.register(spec(tool_id="mcp.gcal.create_event"))

    with pytest.raises(ToolRegistrationError, match="invalid MCP namespace"):
        registry.register_dynamic(
            "gcal", spec(tool_id="mcp.other.create", mcp_server_id="s1", mcp_tool_name="create")
        )

    with pytest.raises(ToolRegistrationError, match="missing MCP identity"):
        registry.register_dynamic("gcal", spec(tool_id="mcp.gcal.create"))

    assert registry.tool_ids() == []


def test_a_duplicate_id_is_refused_and_only_dynamic_tools_can_be_withdrawn(registry):
    """A builtin disappearing at runtime would make the capability set
    depend on something other than the shipped code."""
    registry.register(spec(tool_id="read_file"))

    with pytest.raises(ToolRegistrationError, match="duplicate tool"):
        registry.register(spec(tool_id="read_file", description="an impostor"))
    with pytest.raises(ToolRegistrationError, match="only dynamic tools"):
        registry.unregister("read_file")

    assert registry.get("read_file").description == "A sample tool"


# --------------------------------------------------------------------------
# Field validation
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"receipt_class": "best_effort"}, "invalid receipt class"),
        ({"side_effect_level": "destructive"}, "invalid side-effect level"),
        # There is no "optional" confirmation: a policy the gateway does not
        # understand must not be storable.
        ({"confirmation_policy": "optional"}, "invalid confirmation policy"),
        ({"timeout_s": 0}, "invalid limits"),
        ({"output_limit_bytes": 0}, "invalid limits"),
    ],
)
def test_an_unrecognized_field_value_is_refused(registry, kwargs, match):
    with pytest.raises(ToolRegistrationError, match=match):
        registry.register(spec(**kwargs))

    assert registry.tool_ids() == []


# --------------------------------------------------------------------------
# External tools must disclose, and only to allowlisted hosts
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"provider": None}, "missing disclosure"),
        ({"hosts": ()}, "missing disclosure"),
        ({"data_categories": ()}, "missing disclosure"),
        ({"hosts": ("exfiltration.example.test",)}, "host_not_allowlisted"),
        (
            {"hosts": ("api.example.test", "exfiltration.example.test")},
            "host_not_allowlisted",
        ),
    ],
)
def test_an_external_tool_must_disclose_fully_and_only_to_allowlisted_hosts(
    registry, kwargs, match
):
    with pytest.raises(ToolRegistrationError, match=match):
        registry.register(external(**kwargs))


@pytest.mark.parametrize("disclosure", [{"provider": "example"}, {"hosts": ("api.example.test",)}])
def test_a_local_tool_may_not_carry_disclosure(registry, disclosure):
    """Disclosure on a local tool would let it look external to auditing
    while bypassing egress control."""
    with pytest.raises(ToolRegistrationError, match="disclosure on non-external tool"):
        registry.register(spec(**disclosure))


def test_a_verifiable_external_tool_must_ship_a_verifier(registry):
    """ "Verifiable" without a verifier is a claim, not a capability."""
    with pytest.raises(ToolRegistrationError, match="verify handler required"):
        registry.register(external(receipt_class="verifiable"))

    registry.register(external(receipt_class="verifiable", verify=lambda *_: True))
    assert registry.get("sample_tool") is not None

    # A built disclosure names only a host the tool declared, and a local
    # tool cannot produce one at all.
    tool = external(tool_id="other_tool")
    with pytest.raises(ValueError, match="invalid external disclosure"):
        tool.disclosure(host="somewhere.else.test", opt_in_source="config")
    with pytest.raises(ValueError, match="invalid external disclosure"):
        spec().disclosure(opt_in_source="config")
    assert tool.disclosure(opt_in_source="config")["host"] == "api.example.test"


# --------------------------------------------------------------------------
# Fire-and-forget and parallel safety
# --------------------------------------------------------------------------


def test_fire_and_forget_always_confirms_never_retries_and_is_never_mcp(registry):
    """It cannot be verified after the fact, so the user's approval is the
    only control there is, and a retry would be a duplicate side effect."""
    with pytest.raises(ToolRegistrationError, match="requires always confirmation"):
        registry.register(external(receipt_class="fire_and_forget"))

    with pytest.raises(ToolRegistrationError, match="fire_and_forget MCP tools are forbidden"):
        registry.register_dynamic(
            "gcal",
            external(
                tool_id="mcp.gcal.send",
                receipt_class="fire_and_forget",
                confirmation_policy="always",
                mcp_server_id="s1",
                mcp_tool_name="send",
            ),
        )

    registry.register(
        external(receipt_class="fire_and_forget", confirmation_policy="always", max_retries=5)
    )
    assert registry.get("sample_tool").max_retries == 0


@pytest.mark.parametrize(
    "unsafe",
    [
        {"confirmation_policy": "always"},
        {"confirmation_policy": "required_when_overwriting"},
        {"side_effect_level": "local_reversible"},
        {"memory_distillation": "calendar_event"},
        {"generated_id_params": ("event_id",), "input_schema": GENERATED_SCHEMA},
    ],
)
def test_a_tool_that_confirms_mutates_or_generates_ids_cannot_be_parallel_safe(registry, unsafe):
    with pytest.raises(ToolRegistrationError, match="unsafe parallel tool"):
        registry.register(spec(parallel_safe=True, **unsafe))


def test_parallel_safety_is_granted_never_inferred_from_an_mcp_hint(registry):
    """``readOnlyHint`` is upstream display metadata, not operator authority,
    and the stdio transports may serialize internally anyway.

    The blanket refusal of parallel MCP tools became an operator ratification
    on 2026-08-08 (DECISIONS.md), so what this asserts moved: the registry no
    longer refuses the shape outright, and instead the default an unratified
    MCP tool actually registers with — ``confirmation_policy: "always"``, set
    in `mcp/manager.py` whenever no operator policy exists — is itself
    unparallelizable. That is the structural guarantee, and it is why no
    second allowlist guards this. `tests/security/test_mcp_hostile_server.py`
    owns the other half: that an annotation never sets the flag.
    """
    with pytest.raises(ToolRegistrationError, match="unsafe parallel tool"):
        registry.register_dynamic(
            "exa",
            spec(
                tool_id="mcp.exa.search",
                parallel_safe=True,
                confirmation_policy="always",
                mcp_server_id="s1",
                mcp_tool_name="search",
            ),
        )

    registry.register_dynamic(
        "exa",
        spec(
            tool_id="mcp.exa.search",
            parallel_safe=True,
            confirmation_policy="not_required",
            mcp_server_id="s1",
            mcp_tool_name="search",
        ),
    )
    assert registry.get("mcp.exa.search").parallel_safe is True

    registry.register(spec(parallel_safe=True))
    assert registry.get("sample_tool").parallel_safe is True


# --------------------------------------------------------------------------
# Closed allowlists
# --------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["note", "email", "web_page"])
def test_a_tool_cannot_invent_its_own_memory_artifact_type(registry, kind):
    """No tool opts itself into memory through its own output. A new
    artifact type needs a recorded decision first."""
    with pytest.raises(ToolRegistrationError, match="invalid memory distillation"):
        registry.register(spec(memory_distillation=kind))

    registry.register(spec(memory_distillation="calendar_event"))
    assert registry.get("sample_tool").memory_distillation == "calendar_event"


def test_generated_arguments_must_be_fully_declared_and_hidden_from_the_model(registry):
    """Half-declared, the model could supply the idempotency key itself,
    which is how a "retry" becomes a second event."""
    with pytest.raises(ToolRegistrationError, match="invalid generated argument"):
        registry.register(
            spec(
                generated_id_params=("event_id",),
                input_schema={"type": "object", "properties": {"event_id": {"type": "string"}}},
            )
        )
    with pytest.raises(ToolRegistrationError, match="duplicate generated argument"):
        registry.register(spec(generated_id_params=("event_id", "event_id")))

    tool = spec(generated_id_params=("event_id",), input_schema=GENERATED_SCHEMA)
    registry.register(tool)

    public = tool.public_schema()
    assert "event_id" not in public["input_schema"]["properties"]
    assert public["input_schema"]["required"] == ["title"]

    public["input_schema"]["properties"]["injected"] = {"type": "string"}
    assert "injected" not in registry.get("sample_tool").input_schema["properties"]


def test_a_failed_dynamic_swap_restores_the_previous_tool_set(registry):
    """A partially applied swap would leave the catalog describing tools
    that no longer match the server."""
    registry.register(spec(tool_id="read_file"))
    registry.register_dynamic(
        "gcal", spec(tool_id="mcp.gcal.list", mcp_server_id="s1", mcp_tool_name="list")
    )

    with pytest.raises(ToolRegistrationError):
        registry.swap_dynamic(
            "gcal",
            [
                spec(tool_id="mcp.gcal.create", mcp_server_id="s1", mcp_tool_name="create"),
                spec(tool_id="mcp.gcal.broken", receipt_class="nonsense"),
            ],
        )
    assert registry.tool_ids() == ["mcp.gcal.list", "read_file"]

    registry.swap_dynamic(
        "gcal", [spec(tool_id="mcp.gcal.new", mcp_server_id="s1", mcp_tool_name="new")]
    )
    assert registry.tool_ids() == ["mcp.gcal.new", "read_file"]


def test_the_catalog_describes_capabilities_without_granting_them(registry):
    registry.register(spec(tool_id="read_file"))
    registry.register(spec(tool_id="write_file", side_effect_level="local_reversible"))

    catalog = {
        entry["tool_id"]: entry
        for entry in registry.capability_catalog(allowed_tools={"read_file"})
    }

    assert catalog["read_file"]["available_for_current_goal"] is True
    assert catalog["write_file"]["available_for_current_goal"] is False
    assert [s["tool_id"] for s in registry.schemas(["read_file", "run_shell"])] == ["read_file"]


def test_a_scoped_catalog_filters_without_changing_entries(registry):
    """Opt 1: scoping the decision-call catalog to the plan's tools.

    `scope` filters which rows appear; it never changes a row's shape or
    computation. An unregistered id in `scope` (an MCP withdrawal between
    planning and the iteration) is ignored rather than raising.
    """
    registry.register(spec(tool_id="read_file"))
    registry.register(spec(tool_id="write_file", side_effect_level="local_reversible"))
    registry.register(spec(tool_id="calculate"))

    unscoped = {
        entry["tool_id"]: entry
        for entry in registry.capability_catalog(allowed_tools={"read_file"})
    }
    scoped = {
        entry["tool_id"]: entry
        for entry in registry.capability_catalog(
            allowed_tools={"read_file"}, scope={"read_file", "not_registered"}
        )
    }

    assert set(scoped) == {"read_file"}
    assert scoped["read_file"] == unscoped["read_file"]


# --------------------------------------------------------------------------
# Read-only external declaration (2026-08-17 amendment)
# --------------------------------------------------------------------------


def test_read_only_is_meaningless_off_the_external_level(registry):
    """The flag exists to split external *reads* from external *writes*.

    Everything else is already separated: `none` never reaches the gate rule
    and `local_reversible` is a mutation by definition. Accepting the flag
    there would put a second, redundant classification beside
    `side_effect_level` — the drift the artifact-memory allowlist keeps
    teaching — so registration refuses it rather than ignoring it.
    """
    with pytest.raises(ToolRegistrationError, match="read-only"):
        registry.register(spec(external_read_only=True))

    with pytest.raises(ToolRegistrationError, match="read-only"):
        registry.register(spec(side_effect_level="local_reversible", external_read_only=True))


def test_an_external_read_may_declare_itself_read_only(registry):
    """The whole point: a search or fetch has no effect an asserted criterion
    could ratify, so it is not a mutation gate and the planner is not bound by
    one. The declaration is registration-time and ours, never the provider's.
    """
    registry.register(external(tool_id="reader", external_read_only=True))

    assert registry.get("reader").external_read_only is True


def test_read_only_defaults_to_false_so_a_forgotten_declaration_stays_gated(registry):
    """Fail safe. A mutating tool whose author forgets the field keeps the
    pre-amendment behaviour; only an explicit declaration relaxes anything.
    """
    registry.register(external(tool_id="writer"))

    assert registry.get("writer").external_read_only is False


# --------------------------------------------------------------------------
# Goal-text offer policy: the reminder and write_file gates (2026-09-22/23)
# --------------------------------------------------------------------------


REMINDER_HOST = "reminders.example.test"
SEARCH_HOST = "search.example.test"


@pytest.mark.parametrize(
    "goal,tool_id,offered",
    [
        ("Remind me tomorrow at 9am to call the dentist.", "create_reminder", True),
        (
            "Find three Italian restaurants near me that are open Sunday, compare their "
            "reviews, and remind me Saturday at 10am to book the best one.",
            "create_reminder",
            True,
        ),
        ("Set a reminder.", "create_reminder", True),
        ("Add reminders.", "create_reminder", True),
        ("Remind me.", "create_reminder", True),
        ("Can you add reminders for my meds?", "create_reminder", True),
        ("What reminders do I have?", "create_reminder", False),
        ("Delete my reminder.", "create_reminder", False),
        ("What's the weather today?", "create_reminder", False),
        ("Post a tweet saying hello world.", "create_reminder", False),
        # Trailing punctuation folded the noun token the same way: "file."
        # and "document." never matched _FILE_NOUNS either.
        ("Write a file.", "write_file", True),
        ("Save this to a document.", "write_file", True),
        # Path hint keeps working off the raw goal, verb match unaffected.
        ("Write notes.txt", "write_file", True),
        # No write verb at all.
        ("What's in the file?", "write_file", False),
    ],
)
def test_a_goal_text_gate_matches_a_goal_with_trailing_punctuation(goal, tool_id, offered):
    """`_GOAL_WORD` keeps `.` and `-` so `_goal_authorizes_write_file` can read
    a path fragment such as `notes.txt`; sharing that tokenizer for the
    reminder and write_file noun/verb checks folded a goal's trailing period
    into the word itself, so "Set a reminder." tokenized to "reminder." and
    never matched `_REMINDER_NOUNS`, and "Write a file." tokenized to "file."
    and never matched `_FILE_NOUNS`. Both checks now tokenize on letters
    alone (`_ALPHA_WORD`); `_PATH_HINT` and the bare-verb goal still read the
    raw text, so "Write notes.txt" keeps working off the path fragment.

    The reminder gate was narrowed again 2026-09-23: `create_reminder`
    auto-accepts (it is fire_and_forget, not confirmation_policy always —
    dispatch.py:242-247), so offering it to a goal that only reads or removes
    reminders risks a mutation nobody asked for, not just a confirmation
    prompt. "remind" alone still clears the gate; the bare noun needs a verb
    that asks for a new one.
    """
    registry = build_registry(allowed_hosts=(REMINDER_HOST, SEARCH_HOST), write_file_max_bytes=4096)
    register_external_tools(registry, search_host=SEARCH_HOST, reminder_host=REMINDER_HOST)

    allowed = allowed_tool_ids(registry, goal, project_id=None)

    assert (tool_id in allowed) is offered
