# docling-mcp — local document reading for Nous

The seventh MCP server and the first one this repository did not write. It
converts PDFs (and DOCX/PPTX/XLSX/HTML) into structured text **on this machine,
with no network access at any point**, and exposes them for reading in bounded
pieces rather than as one wall of markdown.

Why an MCP server rather than a `read_pdf` builtin, and what the launcher
contains, is in `docs/project/DECISIONS.md` (2026-08-12). The residual risk is
in `docs/project/RISKS.md`. Read both before changing anything here.

## The pieces

| Piece | Where | Notes |
|---|---|---|
| Bundle (venv + weights) | `/opt/docling-mcp` on the host | ~3 GB, built by `build.sh`, mounted **read-only** at the same path in the container |
| Launcher | `servers/docling_stdio.py` | First-party, baked into the image at `/app/servers/`, pinned by `tests/security/test_docling_launcher.py` |
| Server row | `mcp_servers` table | Created by the ceremony below, not by config |

The container path equals the host path because the `mcp_servers` row stores an
absolute `--bundle` argument, and that string has to mean the same thing in
both places.

## Build the bundle

```bash
deploy/docling-mcp/build.sh          # defaults to /opt/docling-mcp
```

Roughly ten minutes and ~3 GB cold. Re-runnable. It builds the virtualenv
inside `python:3.12-slim` — the base of `nous-harness:latest` — because a
virtualenv is not relocatable across interpreters, and prefetches every model
weight, because the launcher runs offline and refuses to start without them.

## Attach it (the ratification ceremony)

The bundle must exist and the container must have been recreated with the mount
(`docker compose up -d nous`) before step 1.

```bash
cd /root/nous

# 1. Register the server. The launcher takes all of its configuration in argv;
#    no --env is passed, deliberately — the environment is built inside the
#    launcher so it cannot be forgotten or edited into a remote upload.
#    The `--arg=--bundle` spelling is required: argparse reads a bare
#    `--arg --bundle` as a missing value, not as the string "--bundle".
python -m harness.cli.mcp add docling \
  --command /opt/docling-mcp/venv312/bin/python \
  --arg /app/servers/docling_stdio.py \
  --arg=--bundle --arg /opt/docling-mcp \
  --arg=--cache-dir --arg /data/harness-workspace/.docling \
  --purpose "Read local documents (PDF, DOCX, PPTX, XLSX, HTML) into structured text on this machine; no network, no writes outside the workspace cache."

# 2. Enable. This is the discovery step, despite the name: `mcp test` calls
#    the same connect path, and spec-building refuses a row that is not yet
#    enabled (`manager.py:_specs` raises `mcp_server_removed`), so `test`
#    before `enable` returns 502. Enable rolls the row back to disabled if
#    the connection fails, so it is safe to run first.
python -m harness.cli.mcp enable docling

# 3. Vet the tool list. Expect exactly eight, and read the two
#    destructive-hinted ones: they mutate the in-memory copy only, never the
#    file on disk.
python -m harness.cli.mcp test docling

# 4. Give the conversion tool a real timeout. [mcp].default_timeout_s is 30 and
#    a 12-page PDF measured 25.8 s with OCR on — the default fails real
#    documents, and a scanned or long one is far slower.
python -m harness.cli.mcp policy docling convert_document_into_docling_document \
  --timeout 300

python -m harness.cli.mcp list
```

Everything stays at the deny-biased default: `confirmation_policy = always`,
`receipt_class = transactional`, no `--parallel-safe`. Relaxing any of those is
a separate operator act, and for `convert_document_into_docling_document` it is
gated by the RISKS.md revisit condition — that tool accepts a URL as well as a
path, and a URL is fetched outside the egress gateway.

## Using it

`mcp.docling.*` are external-side-effect tools, so they run in the **task
loop**, never in a chat turn. Ask for the PDF in chat and the turn originates a
task (`start_task`); the task does the reading.

The reading path, and why it has four steps rather than one:

1. `convert_document_into_docling_document(source)` → `document_key`.
   Slow (seconds to minutes) and cached in the server process by a hash of the
   source path.
2. `get_overview_of_document_anchors(document_key)` → the heading tree with an
   anchor per item.
3. `search_for_text_in_document_anchors(document_key, text)` → the anchors that
   match.
4. `get_text_of_document_item_at_anchor(document_key, document_anchor)` → that
   one item's text.

A 300-page PDF exceeds any sane observation limit as one blob, so the anchor
walk is the point: the agent finds the section it needs and reads that. The
cache is in-process and dies with the server; a restart means re-converting.

## Operating notes

- **Files must be inside the workspace** (`/data/harness-workspace`). Nothing
  enforces this at the schema level — an MCP tool's schema comes from the server
  and carries no `workspace_path` format, so `resolve_workspace_path` never
  runs on it. The confirmation prompt showing the literal `source` argument is
  the control. Watch it.
- **Rebuild after any docling-mcp version change**, then re-run `mcp test`:
  changed schemas break the snapshot hash and revert relaxed policies, which is
  the system working. Re-acknowledge with `mcp ack`.
- **A dead bundle looks like a dead backend.** After
  `[mcp].unreachable_call_limit` (2) consecutive failures the tools leave the
  catalog. `docker exec nous /opt/docling-mcp/venv312/bin/python
  /app/servers/docling_stdio.py --bundle /opt/docling-mcp --cache-dir /tmp/probe`
  prints the missing artifact and exits 2 if the bundle is incomplete.
- **CPU only, four threads.** A conversion must not take the box away from
  llama.cpp; `OMP_NUM_THREADS` in the launcher is where that is set.
