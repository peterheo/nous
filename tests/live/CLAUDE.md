# CLAUDE.md — `tests/live/`

Commissioning ceremonies against real endpoints. Everything here is auto-marked
`live` by `tests/conftest.py` and deselected from every default run. A plain
`pytest` must collect nothing from this directory — that is asserted, not
assumed.

```sh
.venv/bin/pytest -q -m live    # the only way these run
```

These are **ceremonies, not regression tests**: run when an integration is
commissioned, when the model or endpoints change, and periodically as a drift
check. Never part of the commit or PR gate.

## Invariants

1. **Nothing here runs by accident.** No unmarked test in any other directory
   may acquire a live dependency.
2. **A ceremony performs a real read, a real write, and a real verification.**
   A read-only smoke test is not a commissioning ceremony.
3. **A write is reversible or disposable.**
4. **A failure is diagnosable from the output** — which endpoint, which step.

## What to test

Only what mocks genuinely cannot catch:

```text
OAuth behavior · provider-generated identifiers · timezone handling ·
actual network policy · undocumented response semantics
```

Per integration: read, write, verify, clean up. For the generation and
embedding endpoints: one generation round trip, one embedding round trip
asserting shape and dimension rather than content, and a sweep posting **every
schema the harness sends** (`harness/llm/schemas.py`) to the configured server.

Prompt and context changes are probed here (`test_chat_probes.py`), against a
context carrying core memory *and* retrieval.

Skip cleanly with a clear reason when an endpoint is unreachable or a
credential is absent.

## What not to test

- Anything a fake provider proves. Request construction and normalization are
  `contract/`.
- Model quality (`evals/`, whose live cases are marked there).
- Error paths, retries, or timeouts.
- Exhaustive coverage of a provider's API surface.
- Anything that leaves state behind on a real account.

## Budget

**~10 test functions.** One ceremony per integration — Calendar, Firecrawl, Exa
— plus the llama.cpp generation and embedding round trips, plus
`test_extraction_probes.py`'s parametrized functions. If this directory
grows past a handful, the extras belong in `contract/`.

Nothing is faked here. That is the point, and the reason it stays small.
