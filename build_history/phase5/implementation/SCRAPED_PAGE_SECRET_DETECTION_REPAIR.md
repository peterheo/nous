# Scraped-Page Secret Detection, and the Fetch Fallback Order

Two changes from one investigation into why `mcp.exa.*` and `mcp.firecrawl.*`
"felt unreliable". Governance for the detector change is in `DECISIONS.md`
(2026-07-31, "A URL is judged by its parts").

## What the measurement said

All actions to 2026-07-31:

| tool | calls | failed | rate |
| --- | ---: | ---: | ---: |
| `web_search` (Cloudflare worker) | 53 | 5 | 9.4% |
| `mcp.exa.search` | 14 | 0 | 0.0% |
| `mcp.firecrawl.search` | 4 | 1 | 25.0% |
| `mcp.exa.get_contents` | 32 | 9 | 28.1% |
| `mcp.firecrawl.scrape` | 29 | 15 | 51.7% |
| `mcp.cloudflare.search` | 0 | — | — |

The unreliability is in *fetching*, not searching — exa's search has never
failed. And the causes are mostly not the providers':

- **16 of 25 fetch failures were `secret_detected`** — the harness's own
  detector, not the provider.
- 4 were exa `upstream_invalid_shape` (repaired earlier the same day).
- 4 were firecrawl `upstream_transport_error` during the 07-22→07-27 window
  when its backend was stopped. 1 timeout.

`mcp.cloudflare.search` has never been called: it is the same worker
`web_search` already reaches, but carries `confirmation_policy: "always"` while
the builtin runs under `config:egress.enabled`. Left as is — see "Not done".

## 1. The detector discarded ordinary pages

Probed live against the real AccuWeather page the deployment kept failing on:
29 tokens scored as dense `high_entropy` against a cutoff of 10. Every one was
a markdown link, e.g. `0%](https://www.accuweather.com/…?day=2)` — 104
characters of prose plus a URL, entropy 4.77.

`_TOKEN` is `\S{20,}`, so markdown hands it the link label, the brackets, and
the URL as one token. `_public_url` refused to treat that as a URL because of
the query string, so it fell to `_entropy(token) > 4.5`. Shannon entropy over a
long heterogeneous run measures character diversity, not secrecy — such a token
is above 4.5 as a matter of course. This was never a near miss.

The 2026-07-29 repair (`_embedded_url`) had fixed precisely this shape for
*queryless* URLs. Fragments were disqualified for the same reason and cost the
same way: a page of `#section` anchors — sqlite.org/wal.html — produced 22.

Repaired in `harness/memory/secrets.py`:

- `_public_url` drops the query and fragment restrictions; userinfo still
  disqualifies.
- `_keyed_components` yields query and fragment together, since both carry the
  same `k=v` shape (an OAuth implicit flow really does return
  `#access_token=`).
- `_url_query_redaction_spans` returns `(named, opaque)`. A credential-*named*
  parameter counts toward density; a merely high-entropy value under an
  ordinary name is tallied as `high_entropy_url_path` and excluded, on the same
  reasoning that already excluded hashed path segments.
- `_credential_query_value` short-circuits on `[REDACTED]`, matched without its
  brackets because those are `_URL_WRAPPER` characters and get trimmed.
- The non-URL prefix of a token is scored on its own.

Two of those came out of this work rather than the plan, and both were caught
by tests rather than review: the idempotence bug (the name rule re-matching its
own redaction, which made the re-scan backstop fail every `apikey=` page) and
the marker-trimming bug behind it.

## 2. The fetch fallback offered the worse backend first

`_FETCH_FALLBACK_TOOLS` in `harness/agent/plan.py` is appended to a step in
order, so its first entry is what a step offers the model first. It read
`("mcp.firecrawl.scrape", "mcp.exa.get_contents")` — the 51.7% tool ahead of
the 28.1% one. Swapped, with the measurement recorded in the comment and a note
that both figures are dominated by causes since repaired, so the order should
be revisited rather than treated as settled.

## Tests

`tests/unit/test_secrets.py`, all data added to existing functions so the
directory's 7-function secrets budget is unchanged (52 cases, 4 functions
touched):

- `ORDINARY_PAGES` gains `anchor-links` and `cdn-signature-query-values`
  beside the two existing shapes. Red before the change.
- `CREDENTIALS_IN_URLS` gains a short `pwd=` (caught by parameter name, which
  no entropy measure could do), and a credential as a markdown link label
  before a URL — the prefix guard, which had zero coverage until this case was
  added.
- The credential cases now assert `check(redact(x)) is None`: idempotence is
  load-bearing here, not hygiene, because `_scrub` re-scans.
- `SECRET_DUMPS` parametrizes the density test over bare assignments and a page
  of `apikey=`-bearing URLs, so the half that must still count toward density
  is asserted.

Full offline suite 511 passed, 6 deselected. Ruff clean. Branch coverage of
`harness/memory/secrets.py` 94%; every remaining uncovered line is a
pre-existing defensive `except ValueError` or negative-index guard, none of
them introduced here.

## Not done

- **`mcp.cloudflare.search` left in place**, duplicating `web_search` behind a
  confirmation gate and never once used. Retiring it or dropping its gate is an
  operator act against a server attached by ceremony on 2026-07-29, and was
  raised but not directed.
- **`drop_redacted_results` still discards a whole results[] item** on any
  detector hit. This repair reduces how often the detector fires on ordinary
  content, which shrinks that blast radius, but the all-or-nothing behavior is
  untouched.
- The hex-in-path blind spot is unchanged and still asserted.
