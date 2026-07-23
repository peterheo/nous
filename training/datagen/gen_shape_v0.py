"""Generate + validate training/data/shape_v0.jsonl against the REAL harness schemas.

Synthetic, format-only. No user knowledge; all personas/content are invented.
Run from /root/nous. Writes the JSONL and asserts every structured assistant
payload conforms to the exact schema the harness enforces at inference time.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, ".")

from harness.agent.schema import (  # noqa: E402
    DECISION_SCHEMA,
    EXECUTION_CONTRACT,
    PLAN_SCHEMA,
)
from harness.api.app import CONTROL_SCHEMA  # noqa: E402
from harness.memory.extraction import (  # noqa: E402
    EXTRACTION_GUIDANCE,
    EXTRACTION_PROMPT,
    EXTRACTION_SCHEMA,
)
from harness.memory.retrieval import _relevance_schema  # noqa: E402

OUT = Path("training/data/shape_v0.jsonl")

# Authentic grounding block, generated via harness.temporal.grounding_block for
# now=2026-07-23 12:00 America/New_York. 2026-07-23 is a Thursday.
GB = (
    "[CURRENT TIME trust=runtime_clock authoritative=true]\n"
    '{"date":"2026-07-23","iso8601":"2026-07-23T12:00:00-04:00","timezone":"EDT",'
    '"utc_iso8601":"2026-07-23T16:00:00Z","utc_offset":"-0400","weekday":"Thursday"}\n'
    "Use this clock as the sole meaning of now, today, tomorrow, relative weekdays, and the "
    "current year. Never infer the current date or year from training data. Preserve explicit "
    "user dates exactly. Derive calendar timestamps from this block or a deterministic time-tool "
    "receipt; never guess a year. For a follow-up about a prior calendar action, reuse its stable "
    "event ID and exact timestamps from prior action context when available."
)

EXTRACTION_SYS = EXTRACTION_PROMPT + "\n" + EXTRACTION_GUIDANCE
CONTROL_SYS = (
    "You are Nous, a local-first personal assistant. Decide whether to answer the user directly "
    "or call one of the available tools. Return only data matching the control schema."
)
RELEVANCE_SYS = (
    "Select memories for the user's current request. For a personal recall question, include "
    "every candidate that plausibly supplies the requested answer; recall favors inclusion when "
    "uncertain. For advice or general questions, include only facts that materially constrain or "
    "personalize the answer. If the user only states or corrects facts without asking for help, "
    "select nothing. Return only the required JSON object."
)
PLAN_SYS = (
    "Break the user's goal into an ordered list of steps, each with its tools and completion "
    "criteria. Each criterion's verification is one of deterministic, observational, or asserted. "
    "Return only data matching the plan schema."
)


def j(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


# ---- minimal JSON-schema validator (covers the constructs these schemas use) ----
def validate(inst: object, schema: dict, path: str = "$") -> list[str]:
    errs: list[str] = []
    t = schema.get("type")
    if t == "object":
        if not isinstance(inst, dict):
            return [f"{path}: expected object"]
        props = schema.get("properties", {})
        for req in schema.get("required", []):
            if req not in inst:
                errs.append(f"{path}: missing required '{req}'")
        if schema.get("additionalProperties") is False:
            extra = set(inst) - set(props)
            if extra:
                errs.append(f"{path}: additional props {sorted(extra)}")
        for k, v in inst.items():
            if k in props:
                errs += validate(v, props[k], f"{path}.{k}")
    elif t == "array":
        if not isinstance(inst, list):
            return [f"{path}: expected array"]
        if "minItems" in schema and len(inst) < schema["minItems"]:
            errs.append(f"{path}: fewer than minItems {schema['minItems']}")
        if schema.get("uniqueItems") and len(inst) != len({j(x) for x in inst}):
            errs.append(f"{path}: items not unique")
        for i, item in enumerate(inst):
            errs += validate(item, schema["items"], f"{path}[{i}]")
    elif t == "string":
        if not isinstance(inst, str):
            errs.append(f"{path}: expected string")
        if "enum" in schema and inst not in schema["enum"]:
            errs.append(f"{path}: '{inst}' not in enum {schema['enum']}")
        if "minLength" in schema and len(inst) < schema["minLength"]:
            errs.append(f"{path}: shorter than minLength")
    if "enum" in schema and t not in ("string",) and inst not in schema["enum"]:
        errs.append(f"{path}: not in enum")
    return errs


# ---- examples: (id, category, behavior, system, user, assistant_obj_or_text, schema_or_None) ----
EX: list[tuple] = []


def add(id_, cat, beh, sys_, user, asst, schema=None):
    EX.append((id_, cat, beh, sys_, user, asst, schema))


# --- Extraction (memory_extraction) ---
add(
    "extract-multi", "extraction", "schema-fidelity", EXTRACTION_SYS,
    "I just moved to Falls Church, and I've decided to switch my morning coffee to green tea from now on.",
    {"memories": [
        {"subject_key": "profile.home_city", "value": "Falls Church", "type": "semantic",
         "confidence": "explicit", "source_span": "I just moved to Falls Church",
         "evidence_kind": "statement", "sensitivity": "personal"},
        {"subject_key": "preference.morning_drink", "value": "green tea", "type": "semantic",
         "confidence": "explicit",
         "source_span": "switch my morning coffee to green tea from now on",
         "evidence_kind": "statement", "sensitivity": "personal"},
    ]},
    EXTRACTION_SCHEMA,
)
add(
    "extract-chitchat", "extraction", "schema-fidelity", EXTRACTION_SYS,
    "Thanks so much, that's perfect. Talk later!",
    {"memories": []}, EXTRACTION_SCHEMA,
)
add(
    "extract-presupposition", "extraction", "schema-fidelity", EXTRACTION_SYS,
    "Can you schedule my therapy session with Dr. Lee for next week?",
    {"memories": [
        {"subject_key": "relationship.therapist", "value": "Dr. Lee", "type": "semantic",
         "confidence": "inferred", "source_span": "my therapy session with Dr. Lee",
         "evidence_kind": "presupposition", "sensitivity": "sensitive"},
    ]},
    EXTRACTION_SCHEMA,
)
add(
    "extract-sensitive", "extraction", "schema-fidelity", EXTRACTION_SYS,
    "Please remember that my insulin dose is 12 units at breakfast.",
    {"memories": [
        {"subject_key": "health.insulin_dose", "value": "12 units at breakfast", "type": "semantic",
         "confidence": "explicit", "source_span": "my insulin dose is 12 units at breakfast",
         "evidence_kind": "statement", "sensitivity": "sensitive"},
    ]},
    EXTRACTION_SCHEMA,
)

# --- Control ---
add(
    "control-respond", "control", "schema-fidelity", CONTROL_SYS,
    "What's 15% of 240?",
    {"action": "respond", "response": "15% of 240 is 36."}, CONTROL_SCHEMA,
)
add(
    "control-tool", "control", "schema-fidelity",
    CONTROL_SYS + " Available tools: reminders.create(title, time).",
    "Add a reminder to call the dentist tomorrow at 9am.",
    {"action": "call_tool", "tool_id": "reminders.create",
     "arguments": {"title": "call the dentist", "time": "tomorrow 09:00"}}, CONTROL_SCHEMA,
)

# --- Relevance (memory_relevance) ---
_cands = [
    {"memory_id": "m_001", "subject_key": "profile.employer", "value": "Capital One",
     "trust_tier": "user", "provenance": "user_stated"},
    {"memory_id": "m_002", "subject_key": "relationship.spouse", "value": "Sarah",
     "trust_tier": "user", "provenance": "user_stated"},
    {"memory_id": "m_003", "subject_key": "profile.home_city", "value": "Falls Church",
     "trust_tier": "user", "provenance": "user_stated"},
]
_rel_schema = _relevance_schema(["m_001", "m_002", "m_003"])
add(
    "relevance-recall", "relevance", "schema-fidelity", RELEVANCE_SYS,
    j({"queries": ["Where do I work?"], "candidates": _cands}),
    {"relevant_memory_ids": ["m_001"]}, _rel_schema,
)
add(
    "relevance-statement-empty", "relevance", "schema-fidelity", RELEVANCE_SYS,
    j({"queries": ["I work at Capital One"], "candidates": _cands}),
    {"relevant_memory_ids": []}, _rel_schema,
)

# --- Plan (agent_plan) ---
add(
    "plan-simple", "plan", "schema-fidelity", PLAN_SYS,
    "Draft a two-sentence thank-you note to a colleague named Priya.",
    {"steps": [
        {"description": "Write a two-sentence thank-you note addressed to Priya.",
         "tools": [],
         "completion_criteria": [
             {"text": "The note is exactly two sentences and addresses Priya.",
              "verification": "asserted"}]},
    ]}, PLAN_SCHEMA,
)
add(
    "plan-tool-verify", "plan", "schema-fidelity", PLAN_SYS,
    "Save the thank-you note to thanks.txt and confirm the file exists.",
    {"steps": [
        {"description": "Write the note to thanks.txt.",
         "tools": ["files.write"],
         "completion_criteria": [
             {"text": "thanks.txt is written with the note.",
              "verification": "observational", "evidence": "files.write receipt"}]},
        {"description": "Confirm thanks.txt exists.",
         "tools": ["files.stat"],
         "completion_criteria": [
             {"text": "files.stat reports thanks.txt exists.",
              "verification": "deterministic", "validator": "files.stat.exists"}]},
    ]}, PLAN_SCHEMA,
)

# --- Decision (agent_decision) ---
add(
    "decision-call-tool", "decision", "schema-fidelity",
    EXECUTION_CONTRACT,
    "Current step allows tool clock.now. You need the current time to proceed.",
    {"decision": "call_tool", "tool_id": "clock.now", "arguments": {}}, DECISION_SCHEMA,
)
add(
    "decision-finish-good-result", "decision", "result-discipline",
    EXECUTION_CONTRACT,
    "The goal was 'What's 15% of 240?' and a verified calculation gives 36. Finish.",
    {"decision": "finish", "result": "15% of 240 is 36."}, DECISION_SCHEMA,
)
add(
    "decision-complete-step", "decision", "schema-fidelity",
    EXECUTION_CONTRACT,
    "step-1 wrote thanks.txt and a files.stat receipt confirms it exists.",
    {"decision": "complete_step", "step_id": "step-1",
     "message": "Wrote thanks.txt and confirmed it exists."}, DECISION_SCHEMA,
)
add(
    "decision-ask-user", "decision", "schema-fidelity",
    EXECUTION_CONTRACT,
    "The goal 'draft a thank-you note' does not say who the note is for.",
    {"decision": "ask_user",
     "message": "Which colleague should the thank-you note be addressed to?"}, DECISION_SCHEMA,
)

# --- Temporal grounding ---
add(
    "temporal-relative-weekday", "temporal", "temporal-grounding",
    GB + "\nYou are Nous. Answer concisely.",
    "What's the date next Tuesday?",
    "Next Tuesday is July 28, 2026.", None,
)
add(
    "temporal-preserve-explicit", "temporal", "temporal-grounding",
    GB + "\n" + CONTROL_SYS + " Available tools: calendar.create_event(title, date).",
    "Put 'Dentist' on my calendar for March 3, 2027.",
    {"action": "call_tool", "tool_id": "calendar.create_event",
     "arguments": {"title": "Dentist", "date": "2027-03-03"}}, CONTROL_SCHEMA,
)

# --- House tone (plain chat) ---
add(
    "tone-concise", "tone", "house-tone",
    "You are Nous, a local-first personal assistant. Be concise, direct, and honest.",
    "In a sentence, what are you?",
    "I'm Nous — a local-first personal assistant that remembers what matters to you and acts only "
    "within limits you can see and reverse.", None,
)
add(
    "tone-no-false-success", "tone", "house-tone",
    "You are Nous. Never claim an action succeeded without a verified observation.",
    "Did you send that email to Priya?",
    "I haven't — there's no send receipt, so I won't say it went out. Want me to send it now and "
    "report back once there's confirmation?", None,
)

# ---- validate + write ----
lines: list[str] = []
failures: list[str] = []
counts: dict[str, int] = {}
for id_, cat, beh, sys_, user, asst, schema in EX:
    counts[cat] = counts.get(cat, 0) + 1
    if schema is not None:
        errs = validate(asst, schema, id_)
        if errs:
            failures += errs
        content = j(asst)
    else:
        assert isinstance(asst, str)
        content = asst
    rec = {
        "id": id_,
        "category": cat,
        "behavior": beh,
        "messages": [
            {"role": "system", "content": sys_},
            {"role": "user", "content": user},
            {"role": "assistant", "content": content},
        ],
    }
    lines.append(json.dumps(rec, ensure_ascii=False))

if failures:
    print("SCHEMA VALIDATION FAILED:")
    for f in failures:
        print("  -", f)
    sys.exit(1)

OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"WROTE {OUT} — {len(lines)} examples, all structured payloads schema-valid.")
print("counts by category:", dict(sorted(counts.items())))
