"""Planning prompt templates - Phase 2."""

PLAN_SYSTEM = """Generate a structured execution plan as JSON:
{
  "goal": "string",
  "steps": [
    {"id": 1, "action": "string", "depends_on": [], "checkpoint": true}
  ],
  "requires_tools": false
}
Max 400 tokens. Each step should be actionable and verifiable."""
