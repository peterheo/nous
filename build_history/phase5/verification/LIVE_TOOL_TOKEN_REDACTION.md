# Live Verification — Tool-observation token redaction

- **Verified:** 2026-07-19 against the production `nous` container, live
  database/model, and real Exa endpoint
- **Verdict:** PASS

## Previously failing document

Confirmed task `task_a40e91f6` called only `mcp.exa.get_contents` for
`https://sqlite.org/wal.html`. The action completed, emitted
`tool_tokens_redacted {count: 1, patterns: [high_entropy],
tool_id: mcp.exa.get_contents}`, and the task completed with the real heading
"Write-Ahead Logging" plus a correct fact about WAL concurrency. The receipt
contains only the redacted observation.

Two deployment probes failed closed before the JSON-string-span correction
(`task_c613fd7b`, `task_8b3804ba`); neither persisted or returned the matched
token. They established that JSON-escaped newlines, not raw leaf content, were
creating the remaining serialized match.

## Clean control

Confirmed task `task_81f0a8ea` fetched `https://example.com` through the same
tool and returned `# Example Domain`. Its event window contains one
`tool_completed` event and zero `tool_tokens_redacted` events.

## Weather replay

The original question was replayed verbatim as `task_bc0643c5`: "Hi Nous,
what's the weather for today?" Nous admitted the stored Falls Church location,
completed in five decisions and one `web_search` call, and returned current
temperature, precipitation, humidity, and UV details. It did not reproduce
`task_53231272`'s completed-plan/terminal-fail contradiction.
