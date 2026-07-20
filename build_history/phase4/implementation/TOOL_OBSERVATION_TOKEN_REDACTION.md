# Tool-observation token redaction

## Scope

Implemented the 2026-07-19 ratification in
`DESIGN_OBSERVATION_TOKEN_REDACTION.md`. The detector and every non-tool sink
retain their existing reject semantics. Only completed tool observations gain
best-effort in-place replacement before the final persistence boundary.

## Implementation

- `harness.memory.secrets.redact` applies the existing explicit patterns,
  entropy-token rule, and public-URL path-segment heuristic while returning
  only the safe value, count, and pattern names.
- The gateway keeps `results[]` per-item drop first, then redacts string leaves
  and JSON-encoded string interiors. Constraining the serialized pass to JSON
  string spans prevents escaped newlines from making replacement consume JSON
  syntax while still applying the detector to the encoded envelope.
- The redacted envelope is scanned again. A remaining match, invalid
  replacement, or more than the configured maximum (default 10) fails whole
  with `secret_detected`.
- `tool_tokens_redacted` records only `{tool_id, count, patterns}`. No original
  token, position, or pre-redaction observation is persisted, returned, or
  evented.
- `[egress].max_observation_redactions` exposes the ratified default without
  adding a per-tool policy or changing confirmation disclosures.

## Offline verification

Acceptance coverage proves explicit-pattern, entropy-token, and URL-segment
replacement; clean-output identity; serialized escaped-newline replacement;
the re-scan backstop; the >10 density cutoff; unchanged per-result drop; safe
event payloads; and absence of original tokens from receipts and the complete
test database. Operator inputs and memory writes retain their existing tests
and rejection behavior. The complete suite passes 416 tests with two live tests
deselected; Ruff lint/format are clean.
