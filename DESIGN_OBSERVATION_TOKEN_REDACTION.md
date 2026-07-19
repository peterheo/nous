# Design: Token-Level Redaction for Tool Observations

**Status: ratified 2026-07-19** by the `DECISIONS.md` entry naming the two
§4 amendments (the M17 pattern), with the §8 questions answered as
proposed: uniform scope, >10-redaction density cutoff as a config default,
no disclosure-text change. `BUILD_SPEC_PHASE4.md` §6.5 and the `CLAUDE.md`
hard rule now carry the amended text; this document remains rationale.
Implementation is pending (tests first); the limitation recorded in
`build_history/phase5/verification/LIVE_EXA_ATTACH.md` stands until the
live re-verification against sqlite.org/wal.html passes.

## 1. Problem

Live evidence, 2026-07-19 (Exa attach ceremony): `mcp.exa.get_contents` of
`https://sqlite.org/wal.html` — an ordinary public documentation page —
failed `secret_detected: high_entropy`, deterministically, twice. One
token somewhere in the page text exceeds the detector's 4.5 bits/char
threshold on a ≥20-char token, and a single-document observation fails
whole on any hit. The task had to be completed against a trivially small
page instead.

The class is broad: minified script fragments, long URLs, content hashes,
base64 snippets — any one such token in body text makes a page unfetchable
through `mcp.exa.get_contents`, `mcp.firecrawl.scrape`, and `web_fetch`.
The two search tools escaped this class on the same day only because
list-shaped results get per-item redaction (M14, extended to MCP by the
bridges' `structuredContent`); documents have no item boundary to drop at.

Fail-closed is safe and is the specified behavior. But the tools were
ratified to be *used*, and a fetch surface that rejects a meaningful
fraction of real pages pushes usage back toward less-governed paths. The
utility gap is a real cost; this design prices the fix.

## 2. Current contract

The detector (`harness/memory/secrets.py`) is unchanged by this proposal:
explicit credential patterns (AWS keys, private-key headers, JWT/bearer
shapes, `password=`, webhook URLs) plus Shannon entropy > 4.5 on tokens
≥ 20 chars, with the calibrated public-URL path-segment heuristic.

Disposition today has three tiers, by sink:

| Sink | On detector hit | Where specified |
|---|---|---|
| Memory writes (extraction, consolidation, summaries, ingest) | Reject the candidate; `secret_rejected` event, pattern name only | `BUILD_SPEC.md` §6.4.2 |
| Operator-surface inputs (MCP/schedule registration), scanned per string leaf | Reject the request | `7f2946a`; `BUILD_SPEC_PHASE5.md` §6 (management inputs) |
| Tool observations: `results[]`-shaped | Drop the dirty item, keep clean siblings, `tool_result_redacted` event; fail only when nothing survives | M14; `BUILD_SPEC_PHASE4.md` §6.5 ("any result that is actually redacted fails") read per item |
| Tool observations: everything else (documents, envelopes) | Fail the whole tool with `secret_detected` | `BUILD_SPEC_PHASE4.md` §6.5; gateway final envelope scan |

Only the last row changes. Precedent for in-place replacement already
exists in two ratified places: credential echoes become `[REDACTED]`
inside successful observations (gateway and both bridges), and the MCP
client's capped-text sink substitutes `[REDACTED]` for any value the
detector flags (`harness/mcp/client.py`).

## 3. Proposal

At the gateway's final envelope scan (`harness/tools/gateway.py`, the
`secrets.check(serialized)` sites on both the external and MCP paths),
replace fail-whole with redact-and-continue:

1. Run the existing list-shaped per-item drop first, exactly as today.
2. Scan the serialized envelope. For each match, replace the offending
   span in place with `[REDACTED]`:
   - explicit pattern matches (AWS key, JWT, bearer, `password=`,
     private-key header, webhook URL): replace the regex match span;
   - entropy matches: replace the entire offending `\S{20,}` token;
   - URL path-segment matches: replace the offending path segment.
3. Re-scan the redacted output. **If any match remains, fail the whole
   tool with `secret_detected` exactly as today.** Redaction is
   best-effort; the reject gate stays as the backstop, so the worst case
   is precisely the status quo.
4. Emit `tool_tokens_redacted {tool_id, count, patterns}` — pattern names
   and counts only, never values or positions. The receipt stores the
   redacted output; nothing pre-redaction is ever persisted or returned.

Scope: tool observations only, uniformly — no per-tool flag, no schema
change, no policy-table column. Every other detector sink in the codebase
keeps its current disposition (inventory: `memory/extraction.py`,
`memory/consolidate.py`, `memory/summarize.py`, `ingest/pipeline.py`,
`ingest/containment.py`, `api/app.py` operator surfaces, `mcp/client.py`,
`eval/gates.py`, `eval/external_gates.py` — all unchanged).

## 4. Exact spec deltas (the ratification names these two)

1. `BUILD_SPEC_PHASE4.md` §6.5, the sentence "any result that is actually
   redacted fails the tool with `secret_detected` instead of becoming
   usable evidence" gains: "…except that at the final observation scan,
   matched spans are replaced in place with `[REDACTED]` and the
   observation continues; an observation that still matches after
   replacement fails whole, and nothing pre-redaction is ever persisted,
   returned, or evented."
2. `CLAUDE.md` hard rule: "the secrets detector rejects" becomes "the
   secrets detector rejects inputs and memory writes, and redacts tool
   observations in place; events record only the pattern name."

No stop line moves. Phase 7 is untouched: redacted observations remain
transient task evidence; ingestion still occurs only inside dispatched
task actions under its own containment scan, which keeps reject
semantics.

## 5. Security analysis

Detection power is identical — the same detector, the same thresholds,
run at the same point. What changes is the disposition of the *clean
remainder* of an observation whose dirty spans have been removed.

- A real secret in a fetched page: today the whole page is blocked;
  after, the secret's span is `[REDACTED]` and surrounding text flows.
  The value reaches no sink in either design.
- Partial detection of multi-token secrets (e.g., a PEM body wrapped
  across lines): each detectable line/token is replaced independently;
  any *undetected* fragment would flow — but an undetected fragment flows
  today too, inside any observation that contains no other hit. The
  proposal does not widen the detector's blind spots; the re-scan
  backstop (§3.3) additionally catches matches that only become visible
  after neighboring replacements.
- Adversarial content can inject literal `[REDACTED]` markers to confuse
  a reader; it cannot recover replaced values. Counts/patterns in events
  leak nothing beyond what `secret_rejected` events already record.
- Accepted residual (unchanged from today): the entropy heuristic's
  recorded blind spots (pure hex, digit-clustered short base64) pass in
  both designs; per-result drop and this proposal both inherit them.

## 6. Alternatives rejected

- **Status quo**: safe, already recorded; rejected only if the operator
  judges the utility gap worth pricing — that judgment is the point of
  this document.
- **Raise/tune entropy thresholds for fetch tools**: weakens detection
  globally on exactly the sinks that see the most attacker-controlled
  text; whack-a-mole against real pages.
- **Per-paragraph or per-line drop**: invents an item boundary documents
  don't have; loses whole clean paragraphs to one token; more code for a
  worse floor.
- **Bridge-side pre-redaction**: puts posture in every server instead of
  the one gateway; MCP servers are untrusted by design and the gateway
  must not delegate its contract to them.

## 7. Acceptance tests and verification

Offline, written first: pattern-span and entropy-token replacement each
verified against fixtures; re-scan backstop fails a still-dirty
observation; clean observations byte-identical; `results[]` per-item drop
unchanged; operator surfaces still reject; credential-echo replacement
unchanged; no pre-redaction bytes in the receipt, DB, or events (M13-style
full-store scan in the test DB); `tool_tokens_redacted` payload carries
pattern names and count only.

Live, recorded in a verification file: re-fetch `https://sqlite.org/wal.html`
through `mcp.exa.get_contents` inside a confirmed task — the observation
completes with `tool_tokens_redacted` ≥ 1 and the task reports real page
content; one control fetch of a clean page shows zero redactions.

## 8. Open questions for the operator

1. Ratify as scoped (all tool observations uniformly), or narrow to the
   three document tools (`web_fetch`, `mcp.firecrawl.scrape`,
   `mcp.exa.get_contents`) at the cost of a designation mechanism?
2. Should `tool_tokens_redacted` above a threshold (say, >10 in one
   observation) fail the tool anyway, on the theory that a page that
   dense with hits is more likely exfiltration bait than documentation?
   (Proposed: yes, threshold 10, recorded as a config default.)
3. Does the M12/M16 confirmation-disclosure text need to mention that a
   fetched observation may contain redaction markers? (Proposed: no —
   disclosure covers what leaves the machine, not what returns.)
