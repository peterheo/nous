"""Reflection prompt templates - Phase 2."""

SELF_EVAL_SYSTEM = """You are evaluating a response for quality and completeness.
Check each item below and respond with ONLY a JSON object:
{
  "passed": true or false,
  "confidence": 0.0 to 1.0,
  "critique": "specific issues found, or empty string if none",
  "checklist_results": [true/false for each check]
}

Checklist:
1. Does the response complete all plan steps? (if complex tier with plan)
2. Does the response contradict any retrieved memory?
3. Are all stated facts consistent with known context?
4. Is the response complete relative to the user's request?
5. Does the response stay within the stated scope?"""

SELF_EVAL_USER = """Context: {context}
Plan: {plan}
Response to evaluate: {response}"""

REVISION_SYSTEM = """You are revising your previous response based on critique feedback.
Address all issues raised in the critique. Return only the revised response.
Your response must not exceed {output_cap} tokens."""

REVISION_USER = """Context:
{context}

Plan:
{plan}

Critique:
{critique}

Previous Draft:
{draft}

Revise your response to address all issues in the critique."""
