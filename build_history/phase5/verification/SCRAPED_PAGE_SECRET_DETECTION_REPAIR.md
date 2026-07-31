# Verification — Scraped-Page Secret Detection and Fetch Fallback Order

Live, against the running deployment on peter-sys, 2026-07-31. Implementation:
`../implementation/SCRAPED_PAGE_SECRET_DETECTION_REPAIR.md`. Governance:
`DECISIONS.md`, "A URL is judged by its parts". Commit `6da3b0c`; image rebuilt
and container recreated after the queue was confirmed empty.

## 1. The failure measured before the change

The real AccuWeather page, scraped through the live firecrawl bridge and run
through `observation.normalize` with the shipped detector:

```text
page: 20541 chars
redactions: 29  by pattern: {'high_entropy': 29}
dense (counted against the cutoff of 10): 29
normalize(): failure_reason='secret_detected'
```

Every one of the 29 was a markdown link — `0%](https://www.accuweather.com/…?day=2)`,
104 characters, entropy 4.77. Nothing on the page was a credential.

## 2. Offline

Full suite 511 passed, 6 deselected. `ruff check .` and `ruff format --check .`
clean. Branch coverage on `harness/memory/secrets.py` 94%; the only uncovered
lines are pre-existing defensive `except ValueError` and negative-index guards.

Two new-code lines were uncovered at first pass — the prefix guard in both
`redact` and `check`. That is the guard preventing the widened URL branch from
becoming a hiding place, so a case was added (a credential as a markdown link
label) rather than shipping it untested.

Red-first confirmed on `links-with-query-strings` and `anchor-links`; both
failed on the pre-change detector with `secret_detected`.

## 3. Post-deploy, real pages, in the container

Every page that had ever failed with `secret_detected`, scraped live and
normalized inside the deployed container:

| page | reason | chars reaching the model |
| --- | --- | ---: |
| accuweather.com forecast | `None` | 20,462 |
| sqlite.org/wal.html | `None` | 37,028 |
| anthropic.com/news/claude-opus-5 | `None` | 21,042 |
| weatherbug.com forecast | `None` | 5,955 |
| forecast.weather.gov MapClick | `None` | 12,476 |

Five of five. AccuWeather now yields 2 redactions (1 dense, 1 URL-path) against
29 dense before.

Both changes confirmed live in the container:

```text
fallback order: ('mcp.exa.get_contents', 'mcp.firecrawl.scrape')
query check present: True
```

`sh deploy/check-nous.sh` after the rebuild: status ok, worker alive, crashes 0,
queue 0/0/0, WAL 0 bytes.

## 4. The detector still fails closed

Asserted in the suite rather than live, since these need a real credential:

- The full credential corpus — AWS, private keys, JWT, bearer, password
  assignment, webhook URLs, and the high-entropy backstop — still detected and
  redacted.
- A page of twelve `?apikey=<32-char>` URLs still trips the density cutoff.
- A short `pwd=aB3dE7gH` is now caught, which the pre-change detector reached
  only through the glued token's blunt score — the score this change removes.
- A credential as a markdown link label before a URL is caught by the prefix
  guard.
- Redaction settles: `check(redact(x))` is `None` for every URL credential
  case.

## Not covered

No task-level run yet. The claim that fetch reliability improves is a
prediction from the receipts, not an observation: what should follow is fewer
`tool_failed` events with `reason: "secret_detected"` on
`mcp.firecrawl.scrape` and `mcp.exa.get_contents`, and that is worth
re-measuring after a week of real use rather than assuming. The 51.7% / 28.1%
figures behind the fallback reorder are likewise dominated by causes now
repaired, so the order should be revisited on fresh data.
