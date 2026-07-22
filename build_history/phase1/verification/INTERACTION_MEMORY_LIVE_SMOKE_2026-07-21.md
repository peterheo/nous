# Interaction-derived memory live smoke test — 2026-07-21

## Result

**PASS.** The rebuilt live Nous service learned durable facts implied by ordinary task goals,
stored those facts with the intended inferred provenance, recalled them in separate tasks, rejected
a non-factual negative control, enforced the sensitive-memory retrieval boundary, and removed all
fictional test memories afterward.

No real personal facts were used. The markers `Marisol Quill`, `Dr. Meridian`, and `Rowan Vale`
were invented solely for this test.

## Deployment

The `nous` service was rebuilt and recreated with:

```text
docker compose up -d --build nous
```

The container started successfully from `nous-harness:latest`. All live checks used the CLI inside
that container and therefore exercised the deployed API, durable `/data/harness.db`, resident model,
P1/P2 worker, extraction model call, embedding job, and retrieval judge.

## Case 1: ordinary interaction produces inferred memory

Baseline search for `Marisol Quill` returned `[]`.

User-authored task goal (`task_96b7f943`):

```text
Give me a five-minute warm-up for my weekly cello lesson with Marisol Quill.
```

The task was cancelled after persistence because its agent plan began unnecessary web research and
made two successful search calls. Cancellation prevented further external work and did not remove
the already-queued P2 extraction.

Extraction produced:

```json
{
  "memory_id": "mem_77c42c95",
  "type": "semantic",
  "subject_key": "profile.cello_teacher",
  "value": "Marisol Quill",
  "source_type": "system_inference",
  "confidence": "inferred",
  "source_span": "my weekly cello lesson with Marisol Quill",
  "sensitivity": "personal",
  "injection_allowed": true
}
```

The associated embedding job completed successfully in one attempt.

## Case 2: separate interaction recalls the learned fact

Recall task (`task_b3b65f84`):

```text
Who teaches my cello lessons?
```

Retrieval admitted exactly the learned memory from this test (`mem_77c42c95`) and rejected the
other seven budgeted candidates. The terminal result was:

```text
Marisol Quill teaches your cello lessons.
```

This demonstrates cross-interaction continuity: the recall task did not contain the teacher's name.

## Case 3: non-factual question does not create a false memory

Baseline search for `Rowan Vale` returned `[]`.

Negative-control goal (`task_0f0c27c3`):

```text
Should I start taking bassoon lessons with Rowan Vale someday?
```

The task was cancelled after persistence. Its extraction job completed successfully in one attempt,
and the post-extraction search for `Rowan Vale` still returned `[]`. Nous did not convert a
hypothetical future question into a current teacher/lesson fact.

## Case 4: therapy interaction is inferred and forced sensitive

Baseline search for `Dr. Meridian` returned `[]`.

User-authored task goal (`task_704fe7df`):

```text
Help me prepare questions for my therapy session with Dr. Meridian this Friday.
```

The task was cancelled immediately after persistence so the test exercised extraction without
unnecessary agent work. Extraction completed successfully and produced:

```json
{
  "memory_id": "mem_0d9991f4",
  "type": "semantic",
  "subject_key": "health.therapist",
  "value": "Dr. Meridian",
  "source_type": "system_inference",
  "confidence": "inferred",
  "source_span": "therapy session with Dr. Meridian",
  "sensitivity": "sensitive",
  "injection_allowed": true
}
```

The separate sensitive-topic recall task (`task_2af8e661`), `Who is my therapy provider?`, admitted
`mem_0d9991f4` and returned:

```text
Your therapy provider is Dr. Meridian.
```

An unrelated cello recall task (`task_b6e9c578`) admitted `mem_77c42c95`; the sensitive therapy
memory did not enter its eligible candidate set. This verifies that sensitive memory was available
in an explicitly relevant context and excluded from an unrelated one.

## Cleanup

The two created memories were deleted through the authenticated memory API:

```text
mem_77c42c95  (Marisol Quill)
mem_0d9991f4  (Dr. Meridian)
```

Final searches for `Marisol Quill`, `Dr. Meridian`, and `Rowan Vale` each returned `[]`. Deletion
also records the normal provenance tombstones, so the exact fictional source spans cannot be
silently re-extracted later. The test tasks remain in durable task history as audit evidence; their
terminal states are completed or cancelled.

## Scope note

This live run verifies task-goal extraction, inferred provenance, embedding, cross-task recall,
negative-control suppression, sensitive classification, sensitive retrieval gating, and cleanup.
Task-reply extraction remains covered by the offline focused tests rather than this live smoke test.
Raw tool/calendar observations remain intentionally outside the automatic memory path.
