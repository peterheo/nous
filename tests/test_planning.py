"""Tests for Planning System - Phase 2."""

from src.planning.planner import Planner, PlanResult, PlanStep


class TestPlanStep:
    def test_plan_step_defaults(self):
        step = PlanStep(id=1, action="Do something")
        assert step.id == 1
        assert step.action == "Do something"
        assert step.depends_on == []
        assert step.checkpoint is True
        assert step.tool_required is None

    def test_plan_step_full(self):
        step = PlanStep(
            id=2,
            action="Deploy service",
            depends_on=[1],
            checkpoint=True,
            tool_required="kubectl",
        )
        assert step.depends_on == [1]
        assert step.tool_required == "kubectl"


class TestPlanResult:
    def test_plan_result_defaults(self):
        plan = PlanResult(goal="Test goal", steps=[])
        assert plan.goal == "Test goal"
        assert plan.steps == []
        assert plan.requires_tools is False

    def test_plan_result_with_steps(self):
        steps = [
            PlanStep(id=1, action="Step 1"),
            PlanStep(id=2, action="Step 2", depends_on=[1]),
        ]
        plan = PlanResult(goal="Test goal", steps=steps, requires_tools=True)
        assert len(plan.steps) == 2
        assert plan.requires_tools is True


class TestPlannerParsing:
    def test_parse_valid_plan(self):
        planner = Planner.__new__(Planner)
        text = (
            '{"goal": "Deploy app", '
            '"steps": [{"id": 1, "action": "Build image", "depends_on": [], "checkpoint": true, "tool_required": null}, '
            '{"id": 2, "action": "Push to registry", "depends_on": [1], "checkpoint": true, "tool_required": "docker"}], '
            '"requires_tools": true}'
        )
        result = planner._parse_plan(text, "fallback")
        assert result.goal == "Deploy app"
        assert len(result.steps) == 2
        assert result.requires_tools is True
        assert result.steps[1].depends_on == [1]
        assert result.steps[1].tool_required == "docker"

    def test_parse_plan_with_extra_text(self):
        planner = Planner.__new__(Planner)
        text = 'Here is the plan: {"goal": "Test", "steps": [{"id": 1, "action": "Run tests", "depends_on": [], "checkpoint": true}], "requires_tools": false}'
        result = planner._parse_plan(text, "fallback")
        assert result.goal == "Test"
        assert len(result.steps) == 1

    def test_parse_malformed_fallback(self):
        planner = Planner.__new__(Planner)
        result = planner._parse_plan("not json at all", "fallback task")
        assert result.goal == "fallback task"
        assert len(result.steps) == 1
        assert result.steps[0].action == "fallback task"

    def test_parse_empty_steps_fallback(self):
        planner = Planner.__new__(Planner)
        text = '{"goal": "Test", "steps": [], "requires_tools": false}'
        result = planner._parse_plan(text, "fallback task")
        assert len(result.steps) == 1
        assert result.steps[0].action == "fallback task"

    def test_parse_missing_closing_brace(self):
        planner = Planner.__new__(Planner)
        text = '{"goal": "Test", "steps": [{"id": 1, "action": "Step", "depends_on": [], "checkpoint": true}], "requires_tools": false}'
        result = planner._parse_plan(text, "fallback")
        assert result.goal == "Test"
        assert len(result.steps) == 1


class TestPlannerToJson:
    def test_to_json_serialization(self):
        planner = Planner.__new__(Planner)
        plan = PlanResult(
            goal="Test goal",
            steps=[
                PlanStep(id=1, action="Step 1", depends_on=[], checkpoint=True),
                PlanStep(id=2, action="Step 2", depends_on=[1], checkpoint=True, tool_required="kubectl"),
            ],
            requires_tools=True,
        )
        json_str = planner.to_json(plan)
        assert "Test goal" in json_str
        assert "Step 1" in json_str
        assert "kubectl" in json_str

    def test_to_json_empty_steps(self):
        planner = Planner.__new__(Planner)
        plan = PlanResult(goal="Empty", steps=[], requires_tools=False)
        json_str = planner.to_json(plan)
        assert "Empty" in json_str
        assert '"steps": []' in json_str
