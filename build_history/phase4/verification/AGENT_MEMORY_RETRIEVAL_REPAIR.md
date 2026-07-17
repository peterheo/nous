# Agent Memory Retrieval Repair Verification

- **Verified:** 2026-07-17
- **Full offline Python suite:** 216 passed, 2 live tests deselected
- **Ruff lint and format:** 98 files clean
- **Cloudflare Worker tests:** 6 passed
- **Worker deployment:** version `1927aded-6b0b-4400-965d-a3d3f8e0fb1c`
- **Backfilled memory:** `mem_db1062df` (`profile.home_city`)
- **Final live task:** `task_802de020`
- **Verdict:** automatic retrieval, visibility, session continuity, and evidence-safe search pass

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Mixed statement/question extraction | regression stores the declarative location span before a following question |
| Provenance-preserving backfill | `mem_db1062df` retains “I live in Falls Church, Virginia.” and source event `evt_5f04043e` |
| Automatic location retrieval | “my area” regression admits `profile.home_city` through the deterministic expansion query |
| Retrieval visibility | event and task API expose exact candidate, admitted, and rejected IDs plus degradation reason |
| Shell session continuity | shell test proves one session is created and reused across successive tasks |
| Bounded prior context | same-session test includes prior terminal goal/result and excludes another session |
| Degradation safety | deterministic failure remains fail-closed to no memories; judge failure remains bounded fail-open |
| Redaction safety | a redacted external observation returns `ok=false` and `secret_detected` |
| URL minimization | Worker tests prove result URL query and fragment removal |
| Secret precision | queryless public URL is allowed; a high-entropy query value is still flagged |
| Live end to end | task admitted the location fact, queried exact Falls Church weather, and completed from one non-redacted receipt |

The first post-backfill probe showed why backfill alone was insufficient: the location fact did not
rank among the eight fused candidates for a generic weather goal. The deterministic location query
then admitted it, but the next probe safely exposed a false-positive secret redaction in a public
Weather.com URL. With URL normalization and the refined structured-value check deployed, final task
`task_802de020` admitted `mem_db1062df`, searched “current weather in Falls Church, Virginia today,”
received HTTP 200 from the exact Cloudflare Worker host, and completed in four decisions and one tool
call. Its answer was supported by the persisted title/URL/snippet receipt; no credential was emitted.
