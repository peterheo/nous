# CLAUDE.md — `tests/live/`

Commissioning ceremonies against real endpoints. Everything here is
auto-marked `live` by `tests/conftest.py` and deselected from every default
run. A plain `pytest` must collect nothing from this directory — that is
asserted, not assumed.

```sh
.venv/bin/pytest -q -m live    # the only way these run
```

These are **ceremonies, not regression tests**. They run when a new
integration is commissioned, when the model or endpoints change, and
periodically as a drift check. They are not part of the commit or PR gate,
because a test whose failure can mean "the network is down" cannot gate a
merge.

## Invariants

1. **Nothing here runs by accident.** No unmarked test in any other
   directory may acquire a live dependency; if one does, it is miswritten.
2. **A ceremony performs a real read, a real write, and a real
   verification.** A read-only smoke test is not a commissioning ceremony.
3. **A write is reversible or disposable.** Nothing here mutates real user
   data it cannot clean up.
4. **A failure is diagnosable from the output** — which endpoint, which
   step — because the person running it is usually mid-deploy.

## What to test

Only what mocks genuinely cannot catch:

```text
OAuth behavior · provider-generated identifiers · timezone handling ·
actual network policy · undocumented response semantics
```

Per integration: read, write, verify, clean up. For the generation and
embedding endpoints: one generation round trip, one embedding round trip
asserting shape and dimension rather than content, and a sweep that posts
**every schema the harness sends** (`harness/llm/schemas.py`) to the
configured server. The sweep exists because a toy schema stood in its place
and stayed green while `uniqueItems` on the relevance judge killed every
judged retrieval for a day after the vLLM swap (DECISIONS.md 2026-08-17): only
the real surface can prove the real surface.

Skip cleanly with a clear reason when an endpoint is unreachable or a
credential is absent. A ceremony that errors out on a missing credential
teaches nothing.

## What not to test

- Anything a fake provider proves. Request construction and normalization
  belong in `contract/`.
- Model quality. That is `evals/`, and its live cases are marked there.
- Error paths, retries, or timeouts. Provoking them for real is slow,
  flaky, and already covered.
- Exhaustive coverage of a provider's API surface.
- Anything that leaves state behind on a real account.

## Budget

**~6 test functions.** One ceremony per integration — Calendar, Firecrawl,
Exa — plus the llama.cpp generation and embedding round trips. If this
directory grows past a handful of tests, the extras almost certainly belong
in `contract/`.

Nothing is faked here. That is the entire point, and the reason it stays
small.
