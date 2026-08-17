"""Structured plan production, deterministic validation, and commit."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from typing import Any

from harness.agent import validators
from harness.agent.context import assemble_agent_context
from harness.agent.schema import (
    PLAN_SCHEMA,
    PLAN_SCHEMA_NAME,
    SchemaValueError,
    validate_plan_document,
)
from harness.config import ContextSettings, estimate_tokens
from harness.context.assemble import ContextItem
from harness.llm.client import LLMProvider, StructuredOutputError, TruncatedOutputError
from harness.store import core, sessions, tasks
from harness.store.db import Database
from harness.tools.registry import ToolRegistry


class PlanRejected(ValueError):  # noqa: N818 - domain term from the build spec
    def __init__(self, rule_id: str, detail: dict[str, Any] | None = None) -> None:
        self.rule_id = rule_id
        self.detail = detail or {}
        super().__init__(rule_id)


_GOAL_WORD = re.compile(r"[A-Za-z0-9_.-]+")
_WRITE_VERBS = {"append", "create", "edit", "modify", "overwrite", "save", "update", "write"}
_FILE_NOUNS = {"directory", "document", "file", "folder"}
_REMINDER_VERBS = {"add", "create", "make", "schedule", "set"}
_REMINDER_NOUNS = {"remind", "reminder"}
_PATH_HINT = re.compile(
    r"(?:^|\s)(?:\.?\.?/|~/|[\w.-]+/[\w./-]+|[\w.-]+\.[A-Za-z0-9]{1,12})(?:\s|$)"
)
_SIDE_EFFECT_GUIDANCE = (
    "\nSide-effect verification rule: Every step through the final side-effect step must have at "
    "least one deterministic or observational completion criterion; asserted-only criteria are "
    "not sufficient there. For a step verified by its tool result, use observational evidence "
    'such as "latest.ok".'
    "\nConditional-side-effect rule: Do not put a model judgment such as whether weather is "
    '"nice" in a standalone no-tool asserted-only step before a mutation. Put that judgment in '
    "the same step as the evidence-bearing lookup it evaluates, so the step has both the "
    "observational receipt criterion and any asserted judgment criterion. If the condition is "
    "false at execution time, revise the remaining plan to replace the mutation with one new "
    "no-tool asserted reporting step; do not return only steps that are already complete."
)
_OBSERVATION_GUIDANCE = (
    "\nObservational evidence paths address the tool receipt envelope. Use latest.ok for overall "
    "success, or a path into latest.output for returned tool data. Tool return fields are never "
    "direct children of latest, and where they sit under output depends on how the tool runs. "
    "There are exactly three envelope shapes:\n"
    "- Built-in local tools return their fields directly: latest.output.<field>, for example "
    "latest.output.iso8601 or latest.output.result.\n"
    "- Tools that call an HTTP endpoint (web_search, web_fetch, create_reminder, verify_reminder) "
    "return transport status and parsed payload as siblings: use latest.output.status_code for "
    "the status, and latest.output.body.<field> for a body field, for example "
    "latest.output.body.results. Status is not a body field, and latest.output.results is not "
    "the HTTP payload path.\n"
    "- Any tool whose ID begins with mcp. returns its payload under mcp_result: "
    "latest.output.mcp_result.<field>, for example latest.output.mcp_result.results.\n"
    "A confirmed external mutation also carries what the verification lookup observed, under "
    "latest.reconciliation: latest.reconciliation.<field>, shaped like the verify tool's own "
    "return (mcp_result for an MCP verifier, body for an HTTP one). It is null on every other "
    "receipt. latest.output always holds what the tool itself returned, whatever its "
    "confirmation policy.\n"
    "To address one element of a list, use its index as a path segment: "
    "latest.output.mcp_result.results.0.text reaches the text of the first result, whereas "
    "latest.output.mcp_result.text does not resolve at all. "
    "An evidence path that does not resolve can never be "
    "satisfied, however often the tool succeeds. Each criterion carries exactly one path: "
    'never join two with "and" or a comma. To verify two fields, write a separate criterion '
    "for each."
)
_VALIDATOR_GUIDANCE = (
    '\nDeterministic verification rule: a criterion with verification "deterministic" must carry '
    "a validator naming one of exactly these, called with its arguments: "
    + ", ".join(validators.SIGNATURES[name] for name in sorted(validators.SIGNATURES))
    + ". This set is closed and no other validator name exists, so a plausible-sounding one is "
    "always rejected. Three of the four inspect workspace files; only "
    "observation_field_true(target, path) and observation_equals(target, path, expected) read a "
    'tool receipt. Use the literal target "latest" unless naming an action ID already present in '
    "the task observations. Their path is relative to the receipt envelope and must not start "
    "with latest. For example: observation_equals(latest, output.iso8601, "
    '"2026-08-21T13:00:00-04:00") or observation_field_true(latest, output.ok). '
    "Observational evidence includes its target in the evidence string instead — for example, "
    "latest.output.iso8601. To verify a tool result without comparing an exact value, prefer an "
    "observational criterion with an evidence path."
)
_INFORMATION_SUFFICIENCY_GUIDANCE = (
    "\nInformation sufficiency rule: A successful lookup or search receipt proves tool execution, "
    "not that its output contains every fact needed for the answer. Search-result snippets may be "
    "insufficient, stale, or contradictory. For current-information goals, put every appropriate "
    "follow-up search or content-fetch tool on the lookup step itself: a step's tools array is an "
    "allow-set, so execution may satisfy that one step through any tool in it and move from one "
    "backend to the next without a second step. Do not use "
    "latest.ok as proof that the returned content itself is adequate."
    "\nNo-contingency-step rule: every step you plan is a step that will run. Never write a step "
    "conditional on an earlier step failing or returning too little — no step whose description "
    'begins "if the fetch fails" or "as a fallback". Completing a step requires a receipt from '
    "that step, so such a step can never be completed once it turns out not to be needed, and it "
    "strands the task after the work is already done. A later step is for work that must happen "
    "after an earlier one, never for work that happens only if an earlier one fails."
    "\nSnippet-dating rule: a search result's snippet is cached text from an unknown earlier "
    'crawl, and it carries no timestamp. Relative words inside one — "tonight", "tomorrow", '
    '"Thursday", "this evening" — resolve against that unknown crawl time, never against the '
    'CURRENT TIME block, so a snippet saying "storms Thursday evening" is not evidence about any '
    "particular Thursday. A snippet can therefore never settle a question about a specific date: "
    "fetch the page and read a dated forecast or article. If the fetch fails, say the current "
    "information could not be obtained and let the goal's condition stay unresolved; do not fall "
    "back to reading dates out of snippets."
)
_EXECUTION_EFFICIENCY_GUIDANCE = (
    "\nExecution-efficiency rule: Use the fewest plan steps and tool calls that can fully answer "
    "the goal without weakening verification. Every plan step requires a separate model decision "
    "to complete, and dispatching a tool requires another decision. Prefer one evidence-bearing "
    "step when one tool result can answer the request. Do not add a final no-tool step merely to "
    "summarize, synthesize, or present evidence gathered by earlier steps: the finish decision "
    "does that and carries the exact user-facing answer. The authoritative CURRENT TIME block "
    "already supplies the local instant, date, weekday, timezone, and UTC offset. For a same-day "
    "range such as today's calendar window, derive the start and end timestamps directly from "
    "that trusted clock. Do not call get_current_time or add_duration merely to reconstruct a "
    "date or day boundary already present there; reserve deterministic time tools for a requested "
    "clock observation or actual duration/occurrence arithmetic."
    # A brevity rule lived here for 40 minutes on 2026-08-17 and was reverted on
    # measurement. It worked on what it asked for — descriptions 229 -> 132
    # chars, criterion text 344 -> 190, below llama.cpp on both — and bought
    # almost nothing, because the model answered terseness with *more* criteria
    # (6 against 4) and the JSON scaffolding around each one is most of a plan's
    # tokens: 256 -> 228, an 11% saving. Six live weather probes returned zero
    # clean answers against two of three before it. Do not re-add it without a
    # controlled comparison; the token cost of a plan is criteria count and
    # their scaffolding, not the prose inside them.
    "\nParallel-read rule: Tool schemas mark parallel_safe explicitly. Put independent reads "
    "that can start from the same known arguments in one plan step so execution may issue two "
    "to four of them in one call_tools decision. Never batch calls when one call needs another "
    "call's output, and never infer parallel safety from a tool name, description, or MCP "
    "annotation."
)
# Order is a preference, not just a set: `augment_fetch_steps` appends in this
# sequence, so the first entry is what a step offers the model first. Exa leads
# on measured reliability — over every action to 2026-07-31, exa fetches failed
# 28.1% (9/32) against firecrawl's 51.7% (15/29). Both figures are dominated by
# causes since repaired, so revisit this order rather than treating it as
# settled; what must not recur is the least reliable backend sitting first by
# accident.
_FETCH_FALLBACK_TOOLS = ("mcp.exa.get_contents", "mcp.firecrawl.scrape")
# Every tool that returns page *content*. Two or more of these on one step are
# interchangeable, which is the condition that makes a provider-specific
# evidence path unsatisfiable once a different one serves the call.
_CONTENT_FETCH_TOOLS = ("web_fetch", *_FETCH_FALLBACK_TOOLS)
# Every tool that returns result *references* rather than page content. Each one
# leaves a step needing a way to fetch what it found, so each must trigger
# fallback augmentation. The 2026-07-24 repair listed only `web_search`, so a
# step planned with an MCP search tool alone matched nothing and was left with
# no legal fetch (task_0a92419c, 2026-07-29).
_SEARCH_TOOLS = (
    "web_search",
    "mcp.cloudflare.search",
    "mcp.exa.search",
    "mcp.firecrawl.search",
)
_RECEIPT_FIELDS = validators.RECEIPT_FIELDS
_EVIDENCE_PATH = re.compile(
    r"^latest\.(?:error|ok|tool_id|truncated|(?:output|reconciliation)(?:\.[A-Za-z0-9_-]+)*)$"
)


# Reachable only from a task bound to an enabled project. `run_command` joins
# this set at M52; it is named here so the gate exists before the tool does,
# rather than being remembered afterwards.
PROJECT_ONLY_TOOLS: frozenset[str] = frozenset({"edit_file", "run_command"})


def _goal_authorizes_write_file(goal: str) -> bool:
    words = {word.lower() for word in _GOAL_WORD.findall(goal)}
    stripped = goal.strip().lower()
    return bool(
        words & _WRITE_VERBS
        and (words & _FILE_NOUNS or _PATH_HINT.search(goal) or stripped in _WRITE_VERBS)
    )


def allowed_tool_ids(
    registry: ToolRegistry, goal: str, *, project_id: str | None = None
) -> list[str]:
    """Offer local mutation only when the task is authorized to perform it.

    Two gates, deliberately different in kind. A task bound to an
    operator-registered project may edit inside it, because registration was
    the authorization (Phase 13 §6.6) — durable state, not a reading of the
    goal text. Every other task keeps the pre-Phase-13 word match for
    `write_file`, which is a guess at intent of the sort `router/rules.py`
    already removed once; retiring it is a separate decision with its own
    evidence, not a rider on this one.

    `edit_file` is offered *only* with a project. Outside one there is no
    review surface — no branch, no snapshot, no diff — and precise editing of
    scratch files is not what it is for.
    """
    allowed = registry.tool_ids()
    if project_id is None:
        allowed = [tool_id for tool_id in allowed if tool_id not in PROJECT_ONLY_TOOLS]
        if not _goal_authorizes_write_file(goal):
            allowed = [tool_id for tool_id in allowed if tool_id != "write_file"]
    words = {word.lower() for word in _GOAL_WORD.findall(goal)}
    if not (words & _REMINDER_VERBS and words & _REMINDER_NOUNS):
        allowed = [tool_id for tool_id in allowed if tool_id != "create_reminder"]
    return allowed


def augment_fetch_steps(
    steps: list[dict[str, Any]],
    *,
    registry: ToolRegistry,
    allowed_tools: set[str],
    search_receipt_paths: Mapping[str, list[str]] | None = None,
) -> None:
    """Give web lookup steps every ratified content-fetch fallback.

    web_fetch only reaches the egress allowlist's infrastructure hosts, and
    web_search snippets may not carry enough current information to answer.
    A step planned with either tool alone therefore has no legal move for
    fetching a search-result URL (DECISIONS.md 2026-07-24). Mutates steps in
    place; a fallback tool that is unregistered or not offered to this plan is
    skipped — so the list carries every ratified backend rather than one, and a
    backend withdrawn for being unreachable leaves the others standing
    (DECISIONS.md 2026-07-27).
    """
    for index, step in enumerate(steps):
        lookup_tools = set(step["tools"])
        searches = lookup_tools.intersection(_SEARCH_TOOLS)
        if not (
            searches
            or "web_fetch" in lookup_tools
            or lookup_tools.intersection(_FETCH_FALLBACK_TOOLS)
        ):
            continue
        if searches and "web_fetch" not in step["tools"]:
            later_tools = {tool_id for later in steps[index + 1 :] for tool_id in later["tools"]}
            if any(tool_id in later_tools for tool_id in _FETCH_FALLBACK_TOOLS):
                # The planner already kept search and fetch receipts in separate
                # stages. Do not collapse them back into one step or make the
                # search step perform the explicitly planned fallback early.
                continue
        for tool_id in _FETCH_FALLBACK_TOOLS:
            if (
                tool_id not in step["tools"]
                and tool_id in allowed_tools
                and registry.get(tool_id) is not None
            ):
                step["tools"].append(tool_id)
        # Interchangeability is what makes a provider-specific path unsafe, and
        # it arrives the moment the step holds a second content-fetch backend —
        # whether or not the step also searches. The old `not searches` guard
        # skipped exactly the steps augmentation had just made ambiguous: 27
        # such steps since 2026-07-27, and task_a9fdd87e parked on one.
        if len({tool for tool in step["tools"] if tool in _CONTENT_FETCH_TOOLS}) > 1:
            # Scoped to this step's own search tools: a path some *other* step's
            # search tool produced says nothing about what may gate this one.
            protected = frozenset(
                path
                for tool_id in searches
                for path in (search_receipt_paths or {}).get(tool_id, ())
            )
            _normalize_content_fetch_criteria(step, protected_paths=protected)
    # Last, because augmentation is what creates most of the ambiguity: adding
    # every ratified fetch backend to a search step is exactly what leaves a
    # criterion addressing an envelope the serving tool may not have.
    _normalize_envelope_criteria(steps, registry=registry)


def _compact_terminal_assertions(
    steps: list[dict[str, Any]],
    *,
    completed_identities: set[tuple[str, str]] | None = None,
) -> None:
    """Drop terminal claim-only presentation stages that cannot persist work.

    ``complete_step`` records only that asserted criteria were claimed; it does
    not store an answer. A trailing no-tool stage such as "summarize and
    present" therefore adds a completion decision (and commonly a refused
    premature finish) before the real answer is generated by ``finish``. Keep a
    lone asserted step because it is the whole task, and keep any stage with a
    tool or a verifiable criterion.

    One revision shape is different: when a conditional branch proves empty,
    the planning instruction requires one new no-tool asserted reporting step
    after the completed lookup. That step is the revision's only remaining
    work. Removing it turns the valid repair into a completed-only plan, which
    ``P5_REVISION_PROGRESS`` must reject. Preserve the terminal assertion when
    every step before it is verified progress from the prior plan; ordinary
    presentation stages behind unfinished work are still compacted.
    """
    while len(steps) > 1:
        final = steps[-1]
        criteria = final["completion_criteria"]
        if (
            final["tools"]
            or not criteria
            or any(criterion.get("verification") != "asserted" for criterion in criteria)
        ):
            return
        if completed_identities is not None and all(
            tasks.step_identity(step) in completed_identities for step in steps[:-1]
        ):
            return
        steps.pop()


# The three receipt envelopes `_OBSERVATION_GUIDANCE` teaches, derived from the
# spec rather than a name list so a newly attached tool lands in the right one
# without anyone remembering to edit this.
_ENVELOPE_MARKERS = ("body", "mcp_result")


def _envelope_root(spec: Any) -> str:
    """The envelope segment a tool's payload sits under, inside `latest.output`."""
    if spec.mcp_server_id is not None:
        return "mcp_result"
    if spec.hosts:
        return "body"
    return ""


def _rewrite_envelope(evidence: str, root: str) -> str:
    """Re-root one evidence path onto `root`, preserving whatever it addresses."""
    prefix = "latest.output."
    if not evidence.startswith(prefix):
        return evidence
    rest = evidence[len(prefix) :]
    head, _, tail = rest.partition(".")
    if head in _ENVELOPE_MARKERS:
        rest = tail
    if not rest:
        return "latest.output"
    return f"{prefix}{root}.{rest}" if root else f"{prefix}{rest}"


def _dedupe_criteria(step: dict[str, Any]) -> None:
    """Drop criteria that became identical once their paths were normalized.

    The per-envelope hedge is the shape this exists for: one criterion per
    receipt shape, same sentence, only one of which can ever resolve. Merged
    at the boundary they are the same check written twice.
    """
    seen: set[tuple[Any, ...]] = set()
    kept: list[dict[str, Any]] = []
    for criterion in step["completion_criteria"]:
        key = (
            criterion.get("text"),
            criterion.get("verification"),
            criterion.get("evidence"),
            criterion.get("validator"),
        )
        if key in seen:
            continue
        seen.add(key)
        kept.append(criterion)
    step["completion_criteria"] = kept


def _normalize_envelope_criteria(steps: list[dict[str, Any]], *, registry: ToolRegistry) -> None:
    """Keep a criterion's evidence path addressable by the tool that will serve it.

    Two shapes, and both come from the model being asked for a path it cannot
    always know. `task_105d8803` (2026-08-17) planned one step holding four
    interchangeable *search* tools spanning two envelopes and hedged the only
    way the schema allows — the same criterion twice, once under `body` and
    once under `mcp_result`. `web_search` served the call, the MCP path could
    never resolve, and the step could never complete; the task spent its
    revision budget and parked holding the answer, three times in one probe
    run. `_normalize_content_fetch_criteria` had repaired exactly this shape
    for multi-backend *fetch* steps since 2026-07-27 and never fired here,
    because it keys on what the tools are for rather than on which envelopes
    they span. This is the 2026-07-29 lesson again: a repair that teaches one
    reader a distinction has to find every reader.

    So: more than one search tool on a step means no envelope is knowable and
    every deep path collapses to the boundary they share. Exactly one tool on a
    step means the envelope is knowable exactly, and a path written under the
    wrong one — guaranteed unsatisfiable as written — is re-rooted onto the
    right one. In between, the existing content-fetch normalization already
    holds, and a protected search path still survives it.
    """
    for step in steps:
        specs = [registry.get(tool_id) for tool_id in step["tools"]]
        specs = [spec for spec in specs if spec is not None]
        if len(set(step["tools"]) & set(_SEARCH_TOOLS)) > 1:
            _normalize_content_fetch_criteria(
                step,
                protected_paths=frozenset(),
                success_text="The search receipt reports success.",
            )
        elif len(specs) == 1:
            root = _envelope_root(specs[0])
            for criterion in step["completion_criteria"]:
                evidence = criterion.get("evidence")
                if criterion.get("verification") == "observational" and isinstance(evidence, str):
                    criterion["evidence"] = _rewrite_envelope(evidence, root)
        _dedupe_criteria(step)


def _normalize_content_fetch_criteria(
    step: dict[str, Any],
    *,
    protected_paths: frozenset[str] = frozenset(),
    success_text: str = "The content-fetch receipt reports success.",
) -> None:
    """Make an augmented fetch step verifiable through any allowed backend.

    Firecrawl returns ``mcp_result.markdown`` while Exa returns
    ``mcp_result.results[].text``; HTTP fetches have a third envelope under
    ``body``. Once fallback augmentation admits more than one backend, a
    provider-specific path makes the step impossible to complete after a
    successful alternate call. Require both a successful receipt and a
    non-empty output at the common envelope boundary instead.

    ``protected_paths`` are paths a *search* tool on this step has actually
    produced, so a mixed search-and-fetch step keeps its search criterion
    intact: collapsing that one too would let the step complete without ever
    verifying a URL was found, weakening a check rather than repairing it.
    Search and fetch are not separable by path shape — `mcp.exa.search` and
    `mcp.exa.get_contents` are both under ``mcp_result`` — so the discriminator
    is receipt history, the same projection planning already offers. With no
    history the set is empty and every deep path collapses, which is the safe
    direction: an over-collapsed criterion is weak, never unsatisfiable.
    """
    criteria = step["completion_criteria"]
    normalized_output = False
    for criterion in criteria:
        evidence = criterion.get("evidence")
        if (
            criterion.get("verification") == "observational"
            and isinstance(evidence, str)
            and evidence.startswith("latest.output.")
            and evidence not in protected_paths
        ):
            criterion["evidence"] = "latest.output"
            normalized_output = True
    if normalized_output and not any(
        criterion.get("verification") == "observational"
        and criterion.get("evidence") == "latest.ok"
        for criterion in criteria
    ):
        criteria.append(
            {
                "text": success_text,
                "verification": "observational",
                "evidence": "latest.ok",
            }
        )


def _plan_schema(allowed_tools: list[str]) -> dict[str, Any]:
    schema = copy.deepcopy(PLAN_SCHEMA)
    tool_items = schema["properties"]["steps"]["items"]["properties"]["tools"]["items"]
    tool_items["enum"] = allowed_tools
    return schema


def build_plan_instruction(
    allowed_tools: list[str],
    *,
    revision: bool = False,
    rejection_rule: str | None = None,
    rejection_detail: dict[str, Any] | None = None,
    denial: dict[str, Any] | None = None,
) -> str:
    """Return the exact planner instruction independently of model execution.

    Every rule here is static per allowlist, so hoisting it into the cached
    system block was tried on 2026-08-08 to stop it being re-prefilled: 4934
    tokens per planning call against 516. It was reverted on measurement. Over
    12 real goals the model planned 29 steps with the rules hoisted against 19
    trailing (24 with only the efficiency rule left here), reproducibly, at no
    change in rule violations — and an extra plan step costs a decision call,
    which is worth more than the prefill saved. Position is part of how these
    rules work; do not move them without re-running that comparison.
    """
    instruction = (
        # "Preserve verified progress" does not say how, and how is not
        # guessable: a step keeps the receipts it earned only when its
        # description and tools are byte-identical, because that pair is
        # the lineage identity `equivalent_step_ids` resolves on. Told only
        # to preserve progress, task_075b3f2d (2026-08-01) repaired a dead
        # evidence path correctly but wrote its explanation of the repair
        # into the description field — the one field it had to leave alone
        # — orphaning five confirmed calendar writes and dying on the
        # revision budget while reporting it had done nothing.
        "Produce a revised plan for the task. Preserve verified progress. A step keeps the "
        "observations it has already recorded only if its description and its tools array "
        "are both copied verbatim from the previous plan: that pair identifies the work, and "
        "editing either starts the step over with no receipts. To repair a completion "
        "criterion, copy the step unchanged and change only the criterion."
        if revision
        else "Produce a bounded, verifiable plan for the task."
    ) + (
        f"\nRegistered tool IDs are exactly: {tasks.canonical_json(allowed_tools)}."
        " Use an empty tools array for steps that need no tool. Never invent a tool ID."
        + _SIDE_EFFECT_GUIDANCE
        + _OBSERVATION_GUIDANCE
        + _VALIDATOR_GUIDANCE
        + _INFORMATION_SUFFICIENCY_GUIDANCE
        + _EXECUTION_EFFICIENCY_GUIDANCE
    )
    if denial is not None:
        instruction += (
            f"\nThe previous plan stalled: calling {denial.get('tool_id')} was denied "
            f"({denial.get('reason')}) and retrying it can never succeed under current "
            "policy. Revise the affected step to use different registered tools."
        )
    if rejection_rule is not None:
        instruction += (
            f"\nThe previous plan was rejected by {rejection_rule}: "
            f"{tasks.canonical_json(rejection_detail or {})}. Return a corrected plan."
        )
    return instruction


def validate_plan(
    steps: list[dict[str, Any]],
    *,
    task: tasks.Task,
    registry: ToolRegistry,
    allowed_tools: set[str] | None = None,
    completed_identities: set[tuple[str, str]] | None = None,
    prior_shape: list[tuple[str, str, str]] | None = None,
) -> None:
    if not steps or len(steps) > int(task.budgets["max_steps"]):
        raise PlanRejected(
            "P4_STEP_BUDGET",
            {
                "steps_returned": len(steps),
                "max_steps": int(task.budgets["max_steps"]),
                "repair": (
                    "A plan needs at least one step and no more than max_steps. Merge steps that "
                    "share a tool and a purpose rather than dropping the work they do."
                ),
            },
        )
    if completed_identities is not None and all(
        tasks.step_identity(step) in completed_identities for step in steps
    ):
        # A revision whose every step is already complete finishes the task the
        # moment it commits: `equivalent_step_ids` resolves each replacement
        # onto the receipt its predecessor earned, the plan reads as done, and
        # the agent answers from whatever it had. task_e3d5d58e revised a
        # search → fetch → report plan down to the completed search alone and
        # reported a three-month-old page as today's forecast. This is the last
        # point where "the plan finished" is still distinguishable from "the
        # plan was emptied".
        raise PlanRejected(
            "P5_REVISION_PROGRESS",
            {
                "requirement": (
                    "A revised plan must contain at least one step that is not already "
                    "complete. Every step here repeats work this task has already done, so "
                    "committing it would end the task without addressing what prompted the "
                    "revision. Keep the completed steps that are still correct and add the "
                    "step that obtains what is missing."
                ),
                "completed_steps": len(completed_identities),
            },
        )
    if prior_shape is not None and [tasks.step_shape(step) for step in steps] == prior_shape:
        # A revision that re-commits the plan already in force returns the loop
        # to a bit-identical state — same steps, same criteria, same unmet
        # evidence — so the next iteration decides the same way, and the whole
        # of `max_plan_revisions` is spent without one changed plan. The task
        # then dies reporting a repair budget it exhausted having attempted no
        # repair, which reads in the audit exactly like a model that tried
        # three times and failed. `commit_plan` charges whatever it is handed;
        # this is the last point where a repair prompt still exists.
        raise PlanRejected(
            "P5_REVISION_CHANGES_NOTHING",
            {
                "requirement": (
                    "A revision must change something. This plan repeats the one already in "
                    "force step for step, including every completion criterion, so committing "
                    "it would leave the task exactly where it is and spend a revision doing it."
                ),
                "repair": (
                    "Change the thing that blocked you. If a criterion cannot be satisfied, "
                    "rewrite that criterion and copy its step's description and tools verbatim "
                    "so the receipts already earned still count. If the plan is missing work, "
                    "add the step that does it. If nothing needs to change, do not revise — "
                    "return complete_step for the active step, or finish if the work is done."
                ),
            },
        )
    for step in steps:
        criteria = step["completion_criteria"]
        if not criteria:
            raise PlanRejected("P1_CRITERIA_REQUIRED")
        unknown_tools = [tool_id for tool_id in step["tools"] if registry.get(tool_id) is None]
        if unknown_tools:
            raise PlanRejected("P1_TOOL_REGISTERED", {"unknown_tools": sorted(set(unknown_tools))})
        disallowed_tools = [
            tool_id
            for tool_id in step["tools"]
            if allowed_tools is not None and tool_id not in allowed_tools
        ]
        if disallowed_tools:
            raise PlanRejected(
                "P1_TOOL_ALLOWED", {"disallowed_tools": sorted(set(disallowed_tools))}
            )
        for criterion in criteria:
            verification = criterion.get("verification")
            if verification not in {"deterministic", "observational", "asserted"}:
                raise PlanRejected("P1_VERIFICATION_CLASS")
            if verification == "deterministic" and (
                not isinstance(criterion.get("validator"), str)
                or not validators.is_registered(criterion["validator"])
            ):
                # A bare rule id spends the one allowed retry on a guess: the
                # planner cannot repair a closed set it was never shown. Same
                # empty-detail failure as P2_EVIDENCE_REQUIRED below
                # (task_af4d4db8, 2026-07-25); this sibling kept it until
                # task_767bf643 died at zero steps (2026-07-29).
                raise PlanRejected(
                    "P2_VALIDATOR_REGISTERED",
                    {
                        "rejected_validator": criterion.get("validator"),
                        "registered_validators": [
                            validators.SIGNATURES[name] for name in sorted(validators.SIGNATURES)
                        ],
                        "repair": (
                            "A deterministic criterion must name one of the registered "
                            "validators, called with its arguments. The set is closed, so no "
                            "other name can be made to work. Where the criterion checks a tool "
                            "result, the direct repair is to make it observational with an "
                            "evidence path such as latest.ok instead — that reaches every "
                            "receipt field, whereas three of the four validators inspect "
                            "workspace files. Keep the criterion's text and change how it is "
                            "verified."
                        ),
                    },
                )
            if verification == "deterministic":
                validator = criterion["validator"]
                syntax_error = validators.call_syntax_error(validator)
                if syntax_error is not None:
                    raise PlanRejected(
                        "P2_VALIDATOR_CALL",
                        {
                            "rejected_validator": validator,
                            "reason": syntax_error,
                            "requirement": (
                                "A registered validator must use its exact argument count. "
                                "Receipt validators take latest or a durable action ID as their "
                                "first argument and a receipt-relative path as their second; "
                                "that path does not include latest."
                            ),
                            "repair": (
                                "Use the registered signature with all of its arguments. For an "
                                "exact receipt comparison, use observation_equals(latest, "
                                'output.iso8601, "2026-08-21T13:00:00-04:00") and replace the '
                                "last argument with the criterion's actual expected value; for "
                                "a boolean receipt field, use observation_field_true(latest, "
                                "output.ok). For a presence check that does not compare an exact "
                                "value, change the criterion to observational and use an evidence "
                                "path such as latest.ok."
                            ),
                        },
                    )
            if verification == "observational" and not isinstance(criterion.get("evidence"), str):
                # An empty detail left the repair prompt reading "rejected by
                # P2_EVIDENCE_REQUIRED: {}", so a planner that had just had its
                # evidence rejected dropped the field instead of correcting it
                # (live: task_af4d4db8, 2026-07-25).
                raise PlanRejected(
                    "P2_EVIDENCE_REQUIRED",
                    {
                        "requirement": (
                            "An observational criterion needs an evidence string naming one "
                            "receipt path — latest.ok for tool success, or "
                            "latest.output.<field> for returned tool data. Keep the criterion "
                            "and correct its evidence rather than removing evidence; use "
                            "asserted verification only where no receipt can show the result."
                        )
                    },
                )
            if verification == "observational" and not step["tools"]:
                # A step that permits no tool produces no receipt, so this
                # criterion is unsatisfiable the moment it commits.
                # `_missing_observation_detail` says exactly that at evaluation
                # time, but by then the only remedy is a revision, which mints
                # fresh step ids and orphans the receipts the task already
                # earned — so the replacement is unobservable for the same
                # reason and the next revision is identical. task_075b3f2d
                # (2026-08-01) committed this shape three times and died on
                # max_plan_revisions after writing five real calendar events.
                # Commit is the last point where a repair prompt still exists.
                raise PlanRejected(
                    "P2_EVIDENCE_NEEDS_A_TOOL",
                    {
                        "invalid_evidence": criterion["evidence"],
                        "requirement": (
                            "An observational criterion is checked against a receipt, and a step "
                            "with an empty tools array never produces one, so this criterion can "
                            "never hold."
                        ),
                        "repair": (
                            "If this step reports on work an earlier step already did, its "
                            "criterion is a claim about your own output: use asserted "
                            "verification and drop the evidence field. If it is meant to observe "
                            "a tool result, declare the tool that produces it in this step's "
                            "tools array. Do not keep observational verification on a step that "
                            "calls nothing."
                        ),
                    },
                )
            if verification == "observational":
                evidence = criterion["evidence"]
                action_id, separator, path = evidence.partition(".")
                root = path.split(".", 1)[0]
                if (
                    action_id != "latest"
                    or not separator
                    or root not in _RECEIPT_FIELDS
                    or _EVIDENCE_PATH.fullmatch(evidence) is None
                ):
                    raise PlanRejected(
                        "P2_EVIDENCE_PATH",
                        {
                            "invalid_evidence": evidence,
                            "requirement": (
                                "Use latest.ok for tool success or latest.output.<field> for "
                                "returned tool data. A criterion holds exactly one path: do "
                                'not join two with "and" or a comma — put the second fact in '
                                "a separate criterion. Keep the criterion and correct its "
                                "evidence rather than removing evidence."
                            ),
                            "receipt_fields": sorted(_RECEIPT_FIELDS),
                        },
                    )

    side_effect_indexes = [
        index
        for index, step in enumerate(steps)
        if any(
            registry.get(tool_id) is not None and registry.get(tool_id).side_effect_level != "none"  # type: ignore[union-attr]
            for tool_id in step["tools"]
        )
    ]
    if side_effect_indexes:
        last = max(side_effect_indexes)
        offending_steps = []
        for index, step in enumerate(steps[: last + 1]):
            if not any(
                criterion["verification"] in {"deterministic", "observational"}
                for criterion in step["completion_criteria"]
            ):
                offending_steps.append(
                    {
                        "step_number": index + 1,
                        "declared_tools": step["tools"],
                        "verification_classes": sorted(
                            {criterion["verification"] for criterion in step["completion_criteria"]}
                        ),
                    }
                )
        if offending_steps:
            raise PlanRejected(
                "P3_SIDE_EFFECT_VERIFIABILITY",
                {
                    "requirement": (
                        "Every step through the final side-effect step needs a deterministic "
                        "or observational criterion. Asserted-only criteria are insufficient."
                    ),
                    "offending_steps": offending_steps,
                    "repair": (
                        "Each offending_steps entry names its declared tools. An entry with no "
                        "tools cannot produce a latest.* receipt: merge its judgment into the "
                        "preceding evidence-bearing lookup step, or restructure it to call a "
                        "registered tool and observe that tool's receipt. For an entry with tools, "
                        "add an observational criterion for one of those tools' actual receipt "
                        "paths. Merely adding an evidence field while leaving verification as "
                        "asserted does not change the criterion's verification class. Keep the "
                        "mutation's own observational or deterministic criterion intact."
                    ),
                    "tool_result_example": {
                        "evidence": "latest.ok",
                        "verification": "observational",
                    },
                },
            )
        # A gate must be checked before the thing it gates. An asserted
        # criterion is a self-report evaluated at `complete_step`, which runs
        # only after the step's tool has already fired, so on a side-effect step
        # it can ratify a mutation but never prevent one. task_8d60dc18
        # (2026-07-29) planned `create_event` carrying the asserted criterion
        # "Weather is determined to be nice and event is scheduled", claimed it
        # true, and simultaneously reported the weather was not nice — the third
        # uncommanded conditional mutation in two days. Conditions belong on the
        # evidence-bearing step upstream, exactly where the conditional
        # side-effect rule already puts them, and `write_preconditions` refuses
        # the mutation when one is left unclaimed there.
        # Gate placement asks a narrower question than the verifiability rule
        # above: not "does this step reach outside" but "could an asserted
        # criterion here ratify an effect it was supposed to prevent". A step
        # whose external tools all declare themselves read-only has no such
        # effect, and refusing those plans cost two of five weather tasks on
        # 2026-08-17 — rejected at planning, before any tool ran, for a
        # criterion about search results. The declaration is registered per
        # tool and never inferred (BUILD_SPEC_PHASE4 §0.2); every other
        # side-effect semantic above and downstream still keys off
        # `side_effect_level`, which is what keeps the §0 item 2 guarantee.
        mutating_indexes = [
            index
            for index in side_effect_indexes
            if any(
                (spec := registry.get(tool_id)) is not None
                and spec.side_effect_level != "none"
                and not spec.external_read_only
                for tool_id in steps[index]["tools"]
            )
        ]
        for index in mutating_indexes:
            asserted = [
                criterion["text"]
                for criterion in steps[index]["completion_criteria"]
                if criterion["verification"] == "asserted"
            ]
            if asserted:
                raise PlanRejected(
                    "P3_SIDE_EFFECT_GATE_PLACEMENT",
                    {
                        "offending_step": index + 1,
                        "asserted_criteria": asserted,
                        "requirement": (
                            "A step that calls a side-effecting tool carries only deterministic "
                            "or observational criteria. Asserted criteria there are evaluated "
                            "after the effect has already happened."
                        ),
                        "repair": (
                            "Move each asserted criterion to an earlier evidence-bearing step — "
                            "the lookup whose result decides it. Completing that step without "
                            "claiming the criterion then blocks this mutation, which is how a "
                            'conditional goal ("if X, do Y") is honored when X turns out false. '
                            "Leave this step's observational criterion unchanged."
                        ),
                    },
                )

    estimated = estimate_tokens(tasks.canonical_json(steps))
    if estimated > int(task.budgets["max_output_tokens_plan"]):
        raise PlanRejected(
            "P4_TOKEN_BUDGET",
            {
                "estimated_tokens": estimated,
                "max_output_tokens_plan": int(task.budgets["max_output_tokens_plan"]),
                "repair": (
                    "The plan is too long, not wrong. Shorten step descriptions and criterion "
                    "text and keep the same steps and tools; do not drop verification to fit."
                ),
            },
        )


async def produce(
    database: Database,
    llm: LLMProvider,
    registry: ToolRegistry,
    *,
    task_id: str,
    context_settings: ContextSettings,
    trace_id: str,
    revision: bool = False,
    retrieved_memories: list[ContextItem] | None = None,
    prior_tasks: list[dict[str, object]] | None = None,
    denial: dict[str, Any] | None = None,
) -> tasks.Plan:
    """Produce and commit a plan, repairing/replanning once on any rejection."""
    last_rule = "P0_STRUCTURED_OUTPUT"
    last_detail: dict[str, Any] = {}
    task = tasks.get(database, task_id)
    allowed_tools = allowed_tool_ids(registry, task.goal, project_id=task.project_id)
    capability_catalog = registry.capability_catalog(allowed_tools=set(allowed_tools))
    # Only a revision can empty a plan of its remaining work; a first plan has
    # no completed steps to rebuild itself from.
    completed_identities = tasks.completed_step_identities(database, task_id) if revision else None
    # The plan a revision would replace. Captured before the attempt loop: no
    # commit happens between the attempts, so both compare against the same one.
    prior_shape = tasks.plan_shape(database, task.plan_id) if revision else None
    for attempt in range(2):
        task = tasks.get(database, task_id)
        core_value = core.served(
            database, partition=sessions.partition_of(database, task.session_id)
        )
        messages = assemble_agent_context(
            settings=context_settings,
            task=task,
            steps=tasks.get_steps(database, task.plan_id),
            # Empty, not goal-wide. Planning proposes a plan; it calls nothing
            # and writes no arguments, so the callable set is genuinely empty —
            # which is the case §6.2's contract block already spells out ("an
            # empty TOOL SCHEMAS list only means the current step may not call a
            # tool", and capability questions are answered from the catalog).
            # Signatures are what calling a tool needs; naming one needs the
            # allowlist, which reaches the planner by identity through the
            # catalog and this call's instruction — §6.3's "the prompt and
            # schema carry the same exact allowlist", intact.
            #
            # Sending all 34 authorized signatures to a call that can invoke
            # none of them cost 4,504 tokens of a 13,393-token plan prompt,
            # measured against the live registry on 2026-08-15 — 11.2s of cold
            # prefill on task_aa4f446e, whose plan named 3 of the 34.
            tool_schemas=[],
            capability_catalog=capability_catalog,
            core_memory=core_value.content if core_value else None,
            retrieved_memories=retrieved_memories,
            prior_tasks=prior_tasks,
            observations=tasks.recent_observations(database, task_id),
            # Planning is where evidence paths are written, so this is the only
            # call that needs them; the decision loop reads receipts it already
            # has. Confining it here also keeps it out of every iteration's
            # per-turn region.
            observed_receipt_paths=validators.offered_tool_paths(database, allowed_tools),
            instruction=build_plan_instruction(
                allowed_tools,
                revision=revision,
                rejection_rule=last_rule if attempt else None,
                rejection_detail=last_detail if attempt else None,
                denial=denial,
            ),
        )
        try:
            raw = await llm.chat_structured(
                messages,
                schema_name=PLAN_SCHEMA_NAME,
                schema=_plan_schema(allowed_tools),
                max_output_tokens=int(task.budgets["max_output_tokens_plan"]),
            )
            steps = validate_plan_document(raw)
            augment_fetch_steps(
                steps,
                registry=registry,
                allowed_tools=set(allowed_tools),
                # What the search tools have actually returned, so a mixed
                # search-and-fetch step keeps its search criterion while its
                # provider-specific fetch criterion collapses.
                search_receipt_paths=validators.offered_tool_paths(
                    database, [tool for tool in allowed_tools if tool in _SEARCH_TOOLS]
                ),
            )
            _compact_terminal_assertions(steps, completed_identities=completed_identities)
            validate_plan(
                steps,
                task=task,
                registry=registry,
                allowed_tools=set(allowed_tools),
                completed_identities=completed_identities,
                prior_shape=prior_shape,
            )
        # Before the StructuredOutputError it subclasses: a plan cut off by the
        # token cap never reached the schema, and saying it did sends the next
        # diagnosis at the planner instead of the budget (task_60e1b620,
        # 2026-08-10). The model's only lever is a shorter plan; the operator's
        # is the cap, so the cap rides in the payload.
        except TruncatedOutputError:
            last_rule = "P0_OUTPUT_TRUNCATED"
            last_detail = {
                "reason": "the plan was cut off by the output token limit before it was complete",
                "max_output_tokens_plan": int(task.budgets["max_output_tokens_plan"]),
                "repair": (
                    "Return a shorter plan: fewer steps, and briefer step descriptions and "
                    "criterion text. Do not drop verification to fit."
                ),
            }
        except StructuredOutputError:
            last_rule = "P0_STRUCTURED_OUTPUT"
            last_detail = {"reason": "structured output did not match the schema"}
        except SchemaValueError as error:
            last_rule = f"P0_{error}"
            last_detail = {"reason": str(error)}
        except PlanRejected as error:
            last_rule = error.rule_id
            last_detail = error.detail
        else:
            return tasks.commit_plan(database, task_id, steps, trace_id=trace_id, revision=revision)
        tasks.reject_plan(
            database,
            task_id,
            trace_id=trace_id,
            rule_id=last_rule,
            detail=last_detail,
        )
        if attempt == 0:
            continue
    task = tasks.get(database, task_id)
    failure = f"plan rejected: {last_rule}"
    if last_detail.get("unknown_tools"):
        failure += f" (unknown tools: {', '.join(last_detail['unknown_tools'])})"
    if revision:
        # A revision that cannot be made workable is not the same failure as a
        # first plan that cannot be written: steps have run and receipts are
        # earned, so dying throws away real work and tells the operator only
        # which rule fired. Park and ask instead (DECISIONS.md 2026-08-09) —
        # `reply` already resumes from `waiting_for_user`, so the earned
        # receipts stay usable. A first plan still fails: nothing is lost, and
        # a goal that cannot be planned at all is a different problem.
        tasks.park_for_guidance(
            database,
            task_id,
            question=(
                f"I could not work out how to continue ({last_rule}), so I have stopped "
                "rather than repeat myself. Reply with a different angle to try — a "
                "specific source, a narrower question — or cancel this task."
            ),
            trace_id=trace_id,
        )
        raise PlanRejected(last_rule)
    tasks.transition(
        database,
        task_id,
        "failed",
        trace_id=trace_id,
        expected_version=task.version,
        result=tasks.partial_result(database, task_id, failure),
    )
    raise PlanRejected(last_rule)
