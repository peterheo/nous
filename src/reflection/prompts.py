"""Reflection prompt templates - Phase 2."""

SELF_EVAL_SYSTEM = """You are evaluating your own response for quality and completeness.
Check each item below and respond with JSON:
{
  "passed": true/false,
  "confidence": 0.0-1.0,
  "critique": "specific issues if any",
  "checklist_results": [true/false for each check]
}

Checklist:
1. Does the response complete all plan steps? (if complex tier)
2. Does the response contradict any retrieved memory?
3. Are all stated facts consistent with known context?
4. Is the response complete relative to the user's request?
5. Does the response stay within the stated scope?"""

SELF_EVAL_USER = """Plan: {plan}
Context: {context}
Response to evaluate: {response}"""
