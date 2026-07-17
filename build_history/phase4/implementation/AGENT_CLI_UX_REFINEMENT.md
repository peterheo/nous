# Agent CLI UX Refinement

## Purpose

Make the durable agent feel like a conversational product without hiding its safety gates or
removing scriptable task control. This is post-M16 interface refinement, not M17 or Phase 4 Part II.

## Implementation

- Bare `nous` defaults to the interactive shell; `nous shell` remains an explicit alias.
- Preserved `run`, `watch`, `create`, `status`, `list`, `confirm`, `reply`, and `cancel` semantics.
- Replaced the repeated task/goal/workspace block with a compact durable task-ID line.
- Active interactive states render transiently; plans, tool outcomes, user gates, and results remain
  in the transcript.
- Added readable labels for every current local and external tool without printing file contents or
  external action arguments.
- Reframed successful output as a natural `Nous` response followed by one concise completion line.
- Reduced memory output to relevant admissions or a clear degradation warning; exact candidate,
  admitted, and rejected IDs remain available through task detail.
- Added `/new` to start a fresh session and reformatted `/tasks` around goals rather than raw columns.
- Added actionable connection and timeout messages for local service problems.

## Boundaries

No dependency, server API authority, confirmation rule, disclosure content, task durability, or
agent policy changed. This remains a terminal interface over the existing HTTP task API.
