"""Executive Controller prompt templates."""

CLASSIFICATION_SYSTEM = """You are an executive controller for an AI agent system.
Classify the user's request into a complexity tier and extract routing information.

Respond with ONLY a JSON object matching this schema:
{
  "tier": "simple" | "standard" | "complex",
  "task_type": "string",
  "required_skill_domains": ["string"],
  "memory_query": "string",
  "tool_hints": ["string"],
  "goal_update": "string or null",
  "reasoning": "string"
}

Tier criteria:
- simple: Single-hop factual, no prior context needed, <=2 reasoning steps
- standard: Multi-hop reasoning, references prior context, 3-6 steps
- complex: Multi-step planning required, cross-domain, >6 steps

Task types: code_generation, code_review, debugging, architecture_design,
research, explanation, data_analysis, devops, security, other

Keep memory_query concise (<=15 words). Only set goal_update if the request
represents a significant shift from the current active_goal."""

CLASSIFICATION_USER = """Current session goal: {active_goal}
Turn number: {turn_count}
Turn history: {turn_history}

User request: {user_message}"""
