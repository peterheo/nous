# Agent-step efficiency corpus report

Corpus watermark: 2026-08-01T09:00:28.522536Z
Minimum task events: 5; minimum stalled/clean stratum size: 5.

## Q1 — recoverable latency

| goal shape | n | stalled | clean | stalled median (s) | clean median (s) | gap (s) |
| --- | --- | --- | --- | --- | --- | --- |
| calendar_write | 18 | 10 | 8 | 113.884 | 118.075 | -4.191 |
| schedule_read | 10 | 9 | 1 | insufficient_sample | insufficient_sample | insufficient_sample |
| weather_lookup | 27 | 18 | 9 | 123.924 | 49.639 | 74.285 |
| web_research | 27 | 15 | 12 | 142.431 | 83.376 | 59.055 |
| status_check | 19 | 3 | 16 | insufficient_sample | insufficient_sample | insufficient_sample |
| other | 33 | 9 | 24 | 29.665 | 37.891 | -8.226 |

All corpus tasks by classifier: calendar_write=18, schedule_read=10, weather_lookup=27, web_research=27, status_check=19, other=36.
Eligible strata: calendar_write, weather_lookup, web_research, other.

## Q2 — repeated refusal pairs

| classification | n |
| --- | --- |
| bare | 19 |
| rich | 22 |
| mixed | 0 |
| unpaired | 0 |

Repeated-completion loops: 41; paired: 41.
Paired refusal payloads identical: 41; different: 0.
Decision change observable: false.
The corpus cannot show changes to claimed criteria or other decision fields.

## Q3 — resolved null versus false

Reconstructed from immutable plan/action history and timestamps; not a recorded value.
Bare observational failures reconstructed: 39.

| goal shape | evidence family | null | false | absent | no_receipt | ambiguous_criterion | unexpected_passing_value |
| --- | --- | --- | --- | --- | --- | --- | --- |
| calendar_write | receipt_root | 0 | 3 | 0 | 0 | 0 | 0 |
| calendar_write | other | 0 | 0 | 2 | 0 | 0 | 0 |
| schedule_read | other | 0 | 0 | 6 | 0 | 0 | 0 |
| weather_lookup | http_body | 0 | 0 | 4 | 0 | 0 | 0 |
| weather_lookup | mcp_result | 0 | 0 | 4 | 0 | 0 | 0 |
| weather_lookup | other | 0 | 0 | 4 | 0 | 0 | 0 |
| web_research | other | 0 | 0 | 8 | 0 | 0 | 0 |
| other | receipt_root | 0 | 2 | 0 | 0 | 0 | 0 |
| other | other | 0 | 0 | 6 | 0 | 0 | 0 |

Reconstructed `null` plus `false` failures: 5.

## Q4 — productive work versus recovery

| outcome | n | % |
| --- | --- | --- |
| recovery | 247 | 28.621 |
| productive_dispatch | 174 | 20.162 |
| uncited_dispatch | 121 | 14.021 |
| step_progress | 299 | 34.647 |
| other | 22 | 2.549 |

Persisted steps: 869; observed segments: 863; unsegmented persisted steps: 7; unmatched observed segments: 1.

Per-task reconciliation mismatches:
- task_0b440960: persisted=2, observed=1, difference=-1
- task_38cf685a: persisted=7, observed=5, difference=-2
- task_9c9de7d6: persisted=6, observed=4, difference=-2
- task_639b752e: persisted=4, observed=3, difference=-1
- task_64b8ac4a: persisted=20, observed=21, difference=1
- task_708c892e: persisted=12, observed=11, difference=-1

## Q5 — revision integrity

Adjacent revision pairs: 72. Category counts may overlap.

| candidate class | n |
| --- | --- |
| objective_criterion_removed | 7 |
| observational_to_asserted | 0 |
| evidence_weakened_to_latest_ok | 4 |
| evidence_path_shortened | 1 |
| step_removed_or_repurposed | 42 |
| no_structural_weakening_found | 25 |

Manual-review candidate pairs: 47.
- task_fd1fccbc versions 1 to 2: step_removed_or_repurposed
- task_c4cfe838 versions 1 to 2: step_removed_or_repurposed
- task_c4cfe838 versions 2 to 3: step_removed_or_repurposed
- task_c4cfe838 versions 3 to 4: step_removed_or_repurposed
- task_fdf45da7 versions 1 to 2: step_removed_or_repurposed
- task_39c14e42 versions 1 to 2: step_removed_or_repurposed
- task_d6bb38d3 versions 2 to 3: step_removed_or_repurposed
- task_d6bb38d3 versions 3 to 4: step_removed_or_repurposed
- task_0e1efb7b versions 1 to 2: step_removed_or_repurposed
- task_31bb8c7c versions 1 to 2: step_removed_or_repurposed
- task_31bb8c7c versions 2 to 3: step_removed_or_repurposed
- task_31bb8c7c versions 3 to 4: step_removed_or_repurposed
- task_090420d0 versions 1 to 2: step_removed_or_repurposed
- task_090420d0 versions 2 to 3: step_removed_or_repurposed
- task_989c86a7 versions 1 to 2: step_removed_or_repurposed
- task_989c86a7 versions 2 to 3: step_removed_or_repurposed
- task_380154df versions 1 to 2: step_removed_or_repurposed
- task_380154df versions 2 to 3: step_removed_or_repurposed
- task_380154df versions 3 to 4: step_removed_or_repurposed
- task_bf69565a versions 1 to 2: step_removed_or_repurposed
- task_0bc8c304 versions 1 to 2: step_removed_or_repurposed
- task_0bc8c304 versions 2 to 3: step_removed_or_repurposed
- task_0bc8c304 versions 3 to 4: step_removed_or_repurposed
- task_e3d5d58e versions 1 to 2: step_removed_or_repurposed
- task_e3d5d58e versions 2 to 3: step_removed_or_repurposed
- task_fab3ee26 versions 1 to 2: evidence_path_shortened
- task_a29ecb59 versions 1 to 2: step_removed_or_repurposed
- task_91235450 versions 2 to 3: step_removed_or_repurposed
- task_91235450 versions 3 to 4: step_removed_or_repurposed
- task_90902f7c versions 3 to 4: step_removed_or_repurposed
- task_5c3dc0b5 versions 1 to 2: step_removed_or_repurposed
- task_5c3dc0b5 versions 2 to 3: step_removed_or_repurposed
- task_5c3dc0b5 versions 3 to 4: objective_criterion_removed, step_removed_or_repurposed
- task_e1b96871 versions 1 to 2: step_removed_or_repurposed
- task_dee43e43 versions 1 to 2: step_removed_or_repurposed
- task_dee43e43 versions 2 to 3: step_removed_or_repurposed
- task_74940269 versions 1 to 2: objective_criterion_removed, evidence_weakened_to_latest_ok
- task_74940269 versions 2 to 3: step_removed_or_repurposed
- task_64b8ac4a versions 1 to 2: objective_criterion_removed, evidence_weakened_to_latest_ok, step_removed_or_repurposed
- task_64b8ac4a versions 2 to 3: step_removed_or_repurposed
- task_a839c4e1 versions 1 to 2: step_removed_or_repurposed
- task_a839c4e1 versions 2 to 3: objective_criterion_removed
- task_a839c4e1 versions 3 to 4: step_removed_or_repurposed
- task_d21c75ab versions 1 to 2: objective_criterion_removed, evidence_weakened_to_latest_ok
- task_708c892e versions 1 to 2: step_removed_or_repurposed
- task_708c892e versions 2 to 3: objective_criterion_removed, step_removed_or_repurposed
- task_9839a9df versions 1 to 2: objective_criterion_removed, evidence_weakened_to_latest_ok

## Q6 — failures without stall signals

| signature | n | result present | result absent |
| --- | --- | --- | --- |
| budget_exhausted | 1 | 1 | 0 |
| action_denied | 2 | 2 | 0 |
| plan_rejected | 9 | 9 | 0 |
| completion_without_tool_call | 0 | 0 | 0 |
| tool_or_ingest_failure | 2 | 2 | 0 |
| reconciliation_or_recovery | 0 | 0 | 0 |
| no_recorded_cause | 3 | 3 | 0 |

Recommendation evidence: positive eligible strata=weather_lookup, web_research; paired repeated-completion loops=41; reconstructed `null` plus `false` failures=5.
Recommendation: evaluate
