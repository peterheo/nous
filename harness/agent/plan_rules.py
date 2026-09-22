"""The ordered rule set `validate_plan` runs.

Each rule is a guard with a stable code that feeds the repair prompt, and the
*order* is load-bearing: `PLAN_RULES` is checked head to tail and the first
`PlanRejected` is what the planner is told, so a plan rejected by
`P4_STEP_BUDGET` must never also be reported as `P1_CRITERIA_REQUIRED`. Rules
are pure functions over a `PlanContext` — no database, no model — which makes
each one directly unit-testable with a two-line fixture.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from harness.agent import validators
from harness.config import estimate_tokens
from harness.store import tasks
from harness.tools.registry import ToolRegistry


class PlanRejected(ValueError):  # noqa: N818 - domain term from the build spec
    def __init__(self, rule_id: str, detail: dict[str, Any] | None = None) -> None:
        self.rule_id = rule_id
        self.detail = detail or {}
        super().__init__(rule_id)


_RECEIPT_FIELDS = validators.RECEIPT_FIELDS
_EVIDENCE_PATH = re.compile(
    r"^latest\.(?:error|ok|tool_id|truncated|(?:output|reconciliation)(?:\.[A-Za-z0-9_-]+)*)$"
)


@dataclass(frozen=True, slots=True)
class PlanContext:
    """Everything a plan rule may read. Rules are pure: no database, no model."""

    task: tasks.Task
    registry: ToolRegistry
    allowed_tools: set[str] | None
    completed_identities: set[tuple[str, str]] | None
    prior_shape: list[tuple[str, str, str]] | None


PlanRule = Callable[[list[dict[str, Any]], PlanContext], None]


def step_budget(steps: list[dict[str, Any]], context: PlanContext) -> None:
    if not steps or len(steps) > int(context.task.budgets["max_steps"]):
        raise PlanRejected(
            "P4_STEP_BUDGET",
            {
                "steps_returned": len(steps),
                "max_steps": int(context.task.budgets["max_steps"]),
                "repair": (
                    "A plan needs at least one step and no more than max_steps. Merge steps that "
                    "share a tool and a purpose rather than dropping the work they do."
                ),
            },
        )


def revision_progress(steps: list[dict[str, Any]], context: PlanContext) -> None:
    completed_identities = context.completed_identities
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


def revision_changes_nothing(steps: list[dict[str, Any]], context: PlanContext) -> None:
    if (
        context.prior_shape is not None
        and [tasks.step_shape(step) for step in steps] == context.prior_shape
    ):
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
                    "rewrite that criterion so it describes an achievable outcome; copy the "
                    "step's description and tools verbatim so the receipts already earned "
                    "still count. If the plan is missing work, add the step that does it. "
                    "Every revision must alter at least one step's criteria, tools, or "
                    "description — submitting the same plan again will not be accepted."
                ),
            },
        )


def step_criteria_and_tools(steps: list[dict[str, Any]], context: PlanContext) -> None:
    """Validate every step's criteria and declared tools.

    This stays one function despite raising nine distinct codes. The codes are
    raised inside a single nested loop over steps and their criteria, and
    splitting it would either re-loop nine times — changing which rejection a
    plan with two faults reports, since each of the nine passes would see the
    whole plan before the next runs — or need a step-and-criterion cursor
    threaded through nine cooperating functions to preserve today's first-fault
    order. Neither is a rule; both are the same rule with worse plumbing. Do
    not "finish the job" by splitting it further.
    """
    registry = context.registry
    allowed_tools = context.allowed_tools
    for step in steps:
        criteria = step["completion_criteria"]
        if not criteria:
            raise PlanRejected("P1_CRITERIA_REQUIRED")
        _check_step_tools(step, registry=registry, allowed_tools=allowed_tools)
        for criterion in criteria:
            _check_criterion(criterion, step)


def _check_step_tools(
    step: dict[str, Any], *, registry: ToolRegistry, allowed_tools: set[str] | None
) -> None:
    """The two `P1_TOOL_*` checks factored out of `step_criteria_and_tools`.

    Purely a complexity split, not a second rule: still called once per step,
    in the same position in the loop, so the first-fault order is unchanged.
    """
    unknown_tools = [tool_id for tool_id in step["tools"] if registry.get(tool_id) is None]
    if unknown_tools:
        raise PlanRejected("P1_TOOL_REGISTERED", {"unknown_tools": sorted(set(unknown_tools))})
    disallowed_tools = [
        tool_id
        for tool_id in step["tools"]
        if allowed_tools is not None and tool_id not in allowed_tools
    ]
    if disallowed_tools:
        raise PlanRejected("P1_TOOL_ALLOWED", {"disallowed_tools": sorted(set(disallowed_tools))})


def _check_criterion(criterion: dict[str, Any], step: dict[str, Any]) -> None:
    """The per-criterion `P1_VERIFICATION_CLASS`/`P2_*` checks, factored out of
    `step_criteria_and_tools` for complexity only — see that function's
    docstring. Called once per criterion, in the same order as before.
    """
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


def side_effect_verifiability(steps: list[dict[str, Any]], context: PlanContext) -> None:
    registry = context.registry
    side_effect_indexes = [
        index
        for index, step in enumerate(steps)
        if any(
            registry.get(tool_id) is not None and registry.get(tool_id).side_effect_level != "none"  # type: ignore[union-attr]
            for tool_id in step["tools"]
        )
    ]
    if not side_effect_indexes:
        return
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


def side_effect_gate_placement(steps: list[dict[str, Any]], context: PlanContext) -> None:
    registry = context.registry
    side_effect_indexes = [
        index
        for index, step in enumerate(steps)
        if any(
            registry.get(tool_id) is not None and registry.get(tool_id).side_effect_level != "none"  # type: ignore[union-attr]
            for tool_id in step["tools"]
        )
    ]
    if not side_effect_indexes:
        return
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


def token_budget(steps: list[dict[str, Any]], context: PlanContext) -> None:
    estimated = estimate_tokens(tasks.canonical_json(steps))
    if estimated > int(context.task.budgets["max_output_tokens_plan"]):
        raise PlanRejected(
            "P4_TOKEN_BUDGET",
            {
                "estimated_tokens": estimated,
                "max_output_tokens_plan": int(context.task.budgets["max_output_tokens_plan"]),
                "repair": (
                    "The plan is too long, not wrong. Shorten step descriptions and criterion "
                    "text and keep the same steps and tools; do not drop verification to fit."
                ),
            },
        )


PLAN_RULES: tuple[PlanRule, ...] = (
    step_budget,
    revision_progress,
    revision_changes_nothing,
    step_criteria_and_tools,
    side_effect_verifiability,
    side_effect_gate_placement,
    token_budget,
)
