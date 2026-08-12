# docling-mcp: bundle build and pre-attach verification (2026-08-12)

Ratification record for the seventh MCP server and the first third-party one.
Decision and rationale: `DECISIONS.md` 2026-08-12. Residual risk: `RISKS.md`,
the row beneath the unsandboxed-stdio row it answers.

## What was verified, and against what

Every measurement below ran the **real** `nous-harness:latest` image with the
real `harness/mcp/client.py`, not a fake session — the mount, the launcher, the
interpreter ABI, and the protocol negotiation are exactly the things a fake
cannot check.

```
docker run --rm \
  -v /opt/docling-mcp:/opt/docling-mcp:ro \
  -v /root/nous/servers:/app/servers:ro \
  -v /tmp/dlws:/ws \
  -w /app nous-harness:latest python /ws/incontainer.py
```

### 1. Protocol negotiation across a major SDK version gap — PASS

The one integration risk that could have killed the approach outright:
`docling-mcp` 3.0.0 requires MCP SDK **v2**, and the harness pins `mcp>=1.27,<2`
(`pyproject.toml`). The server's SDK advertises `2026-07-28` as latest; the
harness client supports up to `2025-11-25` and raises
`unsupported_protocol_version` on anything else (`client.py:231`).

Negotiation settled inside the client's supported set and `initialize`
succeeded. **The SDK version gap is not a compatibility problem** — versions
are negotiated per connection, and the two SDKs never share a process. Worth
recording because the obvious reading of the pin says otherwise.

### 2. Tool discovery — PASS, eight tools, none unexpected

```
convert_directory_files_into_docling_document
convert_document_into_docling_document
delete_document_items_at_anchors
get_overview_of_document_anchors
get_text_of_document_item_at_anchor
is_document_in_local_cache
search_for_text_in_document_anchors
update_text_of_document_item_at_anchor
```

The `generation` group is absent, as the launcher's argv intends — eleven tools
that create documents, add content, and write files, including
`save_docling_document`, whose fallback write target is a `_cache` directory
inside its own site-packages (mounted read-only here).

`update_text_of_document_item_at_anchor` and `delete_document_items_at_anchors`
carry `destructiveHint: true`. They were read before ratification: both mutate
the converted copy held in the server's memory. Neither touches the source
file. They stay always-confirmed regardless, and the annotation was treated as
server-authored content that reaches the snapshot hash and nothing else.

### 3. A real PDF, converted offline — PASS

217 KB, 12 pages, text-layer PDF (`Autodesk_FBX_SDK_2020-2_License.pdf`).

| Step | Result |
|---|---|
| `convert_document_into_docling_document` | `is_error=False`, **25.6 s**, `document_key` returned |
| `get_overview_of_document_anchors` | `is_error=False`, 7,370-byte anchor tree, headings correctly typed `section_header-1` |
| `search_for_text_in_document_anchors` | `is_error=False`, returned the matching anchor list |
| `get_text_of_document_item_at_anchor` | `is_error=False`, `"Autodesk ®  FBX ®  SDK 2020"` |

Run with `HF_HUB_OFFLINE=1` and `DOCLING_ARTIFACTS_PATH` pointing at the
read-only bundle, with layout, table structure, and OCR all enabled. **No
network call at any point.**

**The 25.6 s is why `[mcp].default_timeout_s = 30` is not survivable for this
tool.** A 12-page text PDF is close to the easiest real case; a scanned or
long document is far slower. The ceremony sets a 300 s policy timeout, and a
document that needs more than that should be split rather than have the timeout
raised toward the task deadline.

## Two defects found and fixed during the build

Both were fixed in the bundle build, not worked around at call time.

**`libxcb.so.1: cannot open shared object file`** — the first conversion failed
inside `cv2`. `rapidocr` depends on `opencv-python`, which links X11 and OpenGL
libraries that a slim image does not carry and a headless pipeline never uses.
Rejected: adding `libxcb`/`libgl` to `nous-harness:latest`, which would grow the
harness image for a dependency of a dependency of an optional server. Adopted:
`build.sh` swaps in `opencv-python-headless` — the same library without the GUI
backends.

**`InvalidCxxCompiler: No working C++ compiler found`** — TorchDynamo's
inductor backend tries to compile at first inference and the runtime image has
no toolchain. Rejected: installing g++ into the image, for the same reason.
Adopted: `TORCHDYNAMO_DISABLE=1` in the launcher. Eager execution is the right
mode here anyway — conversions are one-shot and short, so compilation would
never amortize.

## A defect the offline suite found in this work

`tests/security/test_docling_launcher.py` exercises `main()`, which calls
`os.environ.clear()`. `monkeypatch` records individual set/delete calls and
cannot restore a wholesale clear, so the first version of these tests stripped
the process environment for every test that ran after it —
`test_import_confinement.py::test_langsmith_tracing_is_switched_off_explicitly`
failed several files later with `KeyError: 'LANGSMITH_TRACING'`, which reads
like a conftest regression and is not one. Fixed with an explicit
save/restore fixture. Recorded because the failure named an innocent file.

## Live attach against the running deployment — DONE

`docker compose up -d --build nous` picked up the read-only mount, then:

```
mcp add docling --command /opt/docling-mcp/venv312/bin/python \
  --arg /app/servers/docling_stdio.py --arg=--bundle --arg /opt/docling-mcp \
  --arg=--cache-dir --arg /data/harness-workspace/.docling
mcp enable docling            # server_id mcpsrv_2d5de792
mcp test docling              # tool_count 8
mcp policy docling convert_document_into_docling_document --timeout 300
```

Eight snapshots recorded in `mcp_tool_snapshots`; `mcp_server_connected` and
`mcp_server_process_started` in `events`. Every tool sits at the deny-biased
default — `confirmation_policy` unset, so `always`; `receipt_class`
`transactional`; `parallel_safe` false, with no acknowledged snapshot. The only
policy row written is the 300 s timeout.

**Live read, spawning the exact stored `mcp_servers` row** against a PDF in the
real workspace (`/data/harness-workspace/sample.pdf`):

| Step | Result |
|---|---|
| `convert_document_into_docling_document` | `is_error=False`, **25.8 s** |
| `search_for_text_in_document_anchors` ("LICENSE") | `is_error=False`, anchor list returned |
| `get_text_of_document_item_at_anchor` (`#/texts/1`) | `"LICENSE AND SERVICES AGREEMENT"` |

The 25.8 s reproduces the pre-deploy 25.6 s, so the read-only mount and the
container's CPU allocation cost nothing measurable.

### Two ceremony findings

**`mcp test` cannot precede `mcp enable`.** `test` and `enable` share
`manager.connect`, and `_apply_tools` → `_specs` reads the server row and
raises `mcp_server_removed` when it is not enabled (`manager.py:230`). So
`test` on a freshly added server returns 502 with only
`mcp_server_connect_failed` in `events` — indistinguishable from a broken
binary, which is how twenty minutes went here. `enable` is the discovery step
and is safe to run first because the route rolls the row back to disabled when
the connection fails (`routers/mcp.py:95`). `deploy/docling-mcp/README.md` now
orders it that way.

**`--arg --bundle` is read by argparse as a missing value.** The `--arg=--bundle`
spelling is required for any argument that begins with a dash. The failure is a
clean CLI error rather than a bad row, but it stops the ceremony dead.

## Closing the `source` parameter (same day)

Prompted by "is there a way to use docling without providing an external URL?".
Both branches of that one parameter were unbounded, and the local-path branch
turned out to be the sharper one: `/secrets` is mounted in this container and
docling parses plain text, so an absolute path was a way to read outside the
jail `read_file` sits in — an MCP schema carries no `workspace_path` format, so
`gateway._validate_paths` never runs on these arguments.

### The measurement that chose the design

A full local conversion — layout, table structure, OCR — was run with every
`AF_INET`/`AF_INET6` connect denied:

```
CONVERTED with all TCP denied in 21.4s
first heading: LICENSE AND SERVICES AGREEMENT
```

**Not one blocked attempt was logged.** The process needs zero network, so a
blanket ban costs nothing and closes every egress path rather than the one
parameter that names a URL.

**Network-namespace isolation, which the risk row had proposed, was rejected on
evidence**: `unshare -n` inside the container returns `Operation not permitted`
(`CapEff: 00000000a80425fb`, no `CAP_SYS_ADMIN`) and `bwrap` is absent. Enabling
it would mean adding `CAP_SYS_ADMIN` — effectively root — in order to reduce
network reach. A guard inside a process we already own is the smaller grant.

### Verified live, through the real MCP client

| Source | Result |
|---|---|
| `https://example.com/paper.pdf` | DENIED 0.14 s |
| `/etc/hostname` | DENIED 0.00 s |
| `/secrets/gcal-oauth` | DENIED 0.00 s |
| `/data/harness-workspace/../../etc/hostname` | DENIED 0.00 s |
| `/data/harness-workspace/sample.pdf` | **ALLOWED**, 21.4 s |

Every refusal lands before any conversion cost. The last row is the one that
matters most: a guard that refuses everything passes every denial test above
and reads PDFs for nobody, so it is asserted separately here and in the suite.

### The descriptions had to change too

`gateway._failure_reason` maps every `MCPProtocolError` to a flat `"mcp_error"`
(`gateway.py:125-131`) — deliberate, since the text is server-authored — so the
carefully worded denials above reach the planner as one word with no guidance.
The advertised description is therefore the only channel that can teach the
boundary, and docling's own wording offers a URL. The launcher now rewrites
both conversion descriptions; `mcp test` confirms the new text is what the
harness sees.

Mutating `Tool.description` propagates to `tools/list`. Mutating the *parameter*
description does not — the JSON schema is cached inside pydantic and three
attempts to refresh it failed. Left alone deliberately: reaching further into
dependency internals for a secondary string would break on any upgrade. So
`source` still reads "The URL or local file path to the document" at the schema
level while the tool description says the opposite and the guard enforces it.

### A ceremony consequence worth knowing

A description reaches the snapshot hash, so **every launcher change is a schema
change**: the first connect after one sees drift, ignores relaxed policies
(§6.6), and records the new hash; the second connect applies them again. The
300 s timeout was silently back at 30 s until a `disable`/`enable` cycle. The
README ceremony now ends with that reconnect.

Re-attached as `mcpsrv_415a51df` (the row was replaced to add `--workspace`).

## Still owed

- A first confirmed `mcp.docling.convert_document_into_docling_document` call
  driven by a real task through the gateway, with the confirmation prompt's
  rendered `source` argument captured. Everything above spawns the stored row
  directly, which proves the server, the mount, the launcher, and both guards —
  it does not exercise `_admit`, the confirmation gate, or the receipt
  envelope. A test PDF is staged at `/data/harness-workspace/sample.pdf`.
- Re-verification of both guards after any bundle rebuild. They patch
  dependency internals (`LocalDocumentConverter.convert_document`,
  `mcp._tool_manager._tools`), and a major docling-mcp version could move
  either choke point without failing loudly.
