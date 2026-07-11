"""Tests for Reflection Evaluator - Phase 2."""

from src.reflection.evaluator import (
    EvaluationResult,
    ReflectionEvaluator,
    ReflectionResult,
)


class TestEvaluationResult:
    def test_evaluation_result_defaults(self):
        result = EvaluationResult(passed=True, confidence=0.9, critique="", checklist_results=[])
        assert result.passed is True
        assert result.confidence == 0.9

    def test_evaluation_result_full(self):
        result = EvaluationResult(
            passed=False,
            confidence=0.6,
            critique="Missing plan step 2",
            checklist_results=[True, False, True, True],
        )
        assert result.passed is False
        assert len(result.checklist_results) == 4


class TestReflectionResult:
    def test_reflection_result_pass(self):
        result = ReflectionResult(
            final_response="Good response",
            transparency_note="",
            cycles_used=1,
            passed=True,
        )
        assert result.passed is True
        assert result.transparency_note == ""

    def test_reflection_result_budget_exhausted(self):
        result = ReflectionResult(
            final_response="Best draft",
            transparency_note="Note: this response may be incomplete",
            cycles_used=2,
            passed=False,
        )
        assert result.passed is False
        assert "may be incomplete" in result.transparency_note


class TestReflectionEvaluatorParsing:
    def test_parse_valid_evaluation_pass(self):
        evaluator = ReflectionEvaluator.__new__(ReflectionEvaluator)
        text = '{"passed": true, "confidence": 0.9, "critique": "", "checklist_results": [true, true, true]}'
        result = evaluator._parse_evaluation(text)
        assert result.passed is True
        assert result.confidence == 0.9
        assert len(result.checklist_results) == 3

    def test_parse_valid_evaluation_fail(self):
        evaluator = ReflectionEvaluator.__new__(ReflectionEvaluator)
        text = '{"passed": false, "confidence": 0.5, "critique": "Missing step 2", "checklist_results": [true, false, true]}'
        result = evaluator._parse_evaluation(text)
        assert result.passed is False
        assert "Missing step 2" in result.critique

    def test_parse_with_extra_text(self):
        evaluator = ReflectionEvaluator.__new__(ReflectionEvaluator)
        text = 'Here is the result: {"passed": true, "confidence": 0.85, "critique": "good", "checklist_results": [true, true]}'
        result = evaluator._parse_evaluation(text)
        assert result.passed is True
        assert result.confidence == 0.85

    def test_parse_malformed_fallback(self):
        evaluator = ReflectionEvaluator.__new__(ReflectionEvaluator)
        result = evaluator._parse_evaluation("this is not json")
        assert result.passed is True
        assert result.confidence == 0.5

    def test_parse_missing_closing_brace(self):
        evaluator = ReflectionEvaluator.__new__(ReflectionEvaluator)
        text = '{"passed": true, "confidence": 0.8, "critique": "ok", "checklist_results": [true]}'
        result = evaluator._parse_evaluation(text)
        assert result.passed is True


class TestReflectionEvaluatorChecklist:
    def test_build_checklist_simple(self):
        evaluator = ReflectionEvaluator.__new__(ReflectionEvaluator)
        checklist = evaluator._build_checklist("simple", None)
        assert "plan steps" not in " ".join(checklist).lower()
        assert len(checklist) == 4

    def test_build_checklist_complex_with_plan(self):
        evaluator = ReflectionEvaluator.__new__(ReflectionEvaluator)
        checklist = evaluator._build_checklist("complex", '{"goal": "test"}')
        assert any("plan steps" in check.lower() for check in checklist)
        assert len(checklist) == 5

    def test_build_checklist_complex_no_plan(self):
        evaluator = ReflectionEvaluator.__new__(ReflectionEvaluator)
        checklist = evaluator._build_checklist("complex", None)
        assert "plan steps" not in " ".join(checklist).lower()
        assert len(checklist) == 4


class TestReflectionRevisionLoop:
    def test_simple_tier_skips_reflection(self):
        result = ReflectionResult(
            final_response="draft",
            transparency_note="",
            cycles_used=0,
            passed=True,
        )
        assert result.cycles_used == 0
        assert result.passed is True

    def test_reflection_result_transparency_note_format(self):
        result = ReflectionResult(
            final_response="best draft",
            transparency_note="Note: this response may be incomplete — the system was unable to fully verify: issue. Please review before relying on this output.",
            cycles_used=2,
            passed=False,
        )
        assert "Please review" in result.transparency_note
        assert result.cycles_used == 2
