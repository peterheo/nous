# The freshness knob was deprecated and the provider read it as "cache is fine" (2026-08-17)

## Symptom, as the operator met it

"Fix exa serving cached pages that are stale." The previous PROGRESS entry had
already flagged it as a surviving fault of the weather work: the Falls Church
answers carried a 2:38 PM reading given at 6:40 PM.

## The evidence, before any hypothesis

Live database, the 15 most recent `mcp.exa.get_contents` actions: **13 returned
`source: "cached"`**, 2 `crawled`. The clearest single row is `action_6fec5`
(2026-08-17T22:27:18Z, `https://www.timeanddate.com/weather/portugal/lisbon`),
whose observation text contains the page's own clock:

> `| Current Time: | Aug 15, 2026 at 12:10:06 pm |`

A two-day-old page, served into a question about today. So the fault reproduces
in production, and it is a fetch-layer fault rather than a planning or chat one.

## What the provider says

Probing `POST https://api.exa.ai/contents` directly, on the three URLs
production had just fetched, one variable changed at a time:

| URL | `livecrawl: "preferred"` (shipped) | `maxAgeHours: 1` |
|---|---|---|
| `timeanddate.com/weather/portugal/lisbon` | `cached` — page clock *Aug 15, 12:10* | `cached` — crawl 504s, falls back |
| `met.ie/forecasts/Dublin` | `cached` — *Issued at 17 August 05:30* | `crawled` — *Issued at 17 August 16:00* |
| `accuweather.com/.../falls-church/...` | `cached` | `crawled` |

And sending both parameters returns the provider naming its own contract:

```
HTTP 400 {"error":"Cannot set both 'livecrawl' and 'maxAgeHours'.
          Use 'maxAgeHours' instead (livecrawl is deprecated).","tag":"INVALID_REQUEST"}
```

Two further probes fix the boundaries. `maxAgeHours: 0` on the timeanddate URL
returns HTTP 200 with an empty `results` and
`{"tag": "CRAWL_LIVECRAWL_TIMEOUT", "httpStatusCode": 504}` — the 2026-07-31
regression, reproduced on demand. And no response variant carries a crawl
timestamp of any kind: the result keys are `author, favicon, id, image, title,
url` (plus `text`), and `statuses` holds only `id, status, source`.

## The fault

`servers/exa_bridge.py:193` sent `livecrawl: "preferred"`, adopted 2026-07-31 to
undo `maxAgeHours: 0`. `livecrawl` is the deprecated spelling — the 2026-07-27
DECISIONS entry had already recorded that, four days before the bridge adopted
it — and it is not a synonym for the current control. The provider honours
`"preferred"` as permission to serve the cache, which is the measured 13-of-15.

## The repair

Remove / repair / augment: **repair**, one parameter at one site. No branch, no
flag, no fallback path — the whole point of a nonzero bound is that the
degradation already lives in the provider.

- `servers/exa_bridge.py` sends `{"ids": [url], "text": True, "maxAgeHours": 1}`.
  Above `0`, a stored copy is acceptable, so a crawl failure degrades to it
  instead of failing the fetch; at `0` it is fatal. That is the difference
  between the two earlier settings, and it is semantic, not a tuning choice.
- Bridge `SERVER_VERSION` 1.2.0 → 1.3.0, matching how the 2026-07-31 change was
  versioned.
- The tool description is unchanged: it already tells the model to check
  `source` and `published_date` before answering a question about a date.
- Freshness stays a bridge constant. Operator decision, asked and answered:
  no `max_age_hours` tool argument, because every other knob here is
  operator-set and a widened schema is one more thing the registry, the model,
  and the contract tests must carry.

## Red before green

`tests/contract/test_provider_bridges.py::test_a_fetch_bounds_cache_age_rather_than_naming_the_deprecated_knob`
(renamed from `..._prefers_a_live_crawl_but_reports_when_it_got_a_cached_one`)
asserts `livecrawl` absent and `maxAgeHours == 1`. Run against the unmodified
bridge it fails on the first assertion:

```
assert 'livecrawl' not in {'ids': [...], 'livecrawl': 'preferred', 'text': True}
```

Then green. Contract file 47 passed; `tests/contract tests/unit` 249 passed;
ruff check and format clean.

## Live verification

Through `tool_get_contents` itself, not the raw API, with the real credential:
all three production URLs return bodies, Met Éireann at its **16:00** issuance
rather than 05:30. All three report `source: "cached"` on this run — correctly,
because the probes above had crawled them minutes earlier and the caches are now
younger than the bound. That is the fix working, and it also demonstrates the
residual ambiguity below.

## Knowingly not fixed

- **No age is available.** With no crawl timestamp in the response, `source`
  remains the entire staleness signal and cannot be turned into an age.
- **`source: "cached"` is two states wearing one name** — "younger than the
  bound" and "the live crawl failed, this is whatever was stored".
  `timeanddate.com` is reliably the second (504 on every crawl attempt) and its
  two-day-old page still comes back. Refusing it is exactly the 2026-07-31
  regression, so it is left visible to the caller instead.

## Deployment

The bridge ships inside the image (`/app/servers/exa_bridge.py`), so this takes
effect only on a rebuild — `docker compose up -d --build nous`. Not done here;
operator's call.
