"""Planning prompt templates - Phase 2."""

PLAN_SYSTEM = """Generate a structured execution plan as JSON:
{
  "goal": "string",
  "steps": [
    {"id": 1, "action": "string", "depends_on": [], "checkpoint": true, "tool_required": null}
  ],
  "requires_tools": false
}
Max 400 tokens. Each step should be actionable and verifiable.
Steps should be ordered by dependency. Mark checkpoint: true for steps that need verification."""

PLAN_USER = """Task: {task}

Context: {context}

Generate a structured plan to complete this task."""
