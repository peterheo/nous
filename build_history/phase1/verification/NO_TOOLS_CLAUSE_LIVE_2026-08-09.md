# Live verification — §6.2 no-tools clause names the task route (2026-08-09)

Amendment recorded in `DECISIONS.md` ("The no-tools refusal names the task
route"). Verified against the running deployment on peter-sys, through
`POST /chat` over the companion path the phone uses
(`https://peter-sys.tail8078de.ts.net/nous`), model `llama-gen` at :11235.

## What prompted it

Asked about the weather from the phone, Nous answered "I cannot provide
real-time weather information… check a weather website or app". Correct —
`BUILD_SPEC.md:338` offers tools only when the message references a file or
path, so `chat.py` injects the no-tools clause — and a dead end, because a
durable task reaches `web_search` and the refusal never said so.

## Three wordings, measured

Probes assembled a chat-shaped context and called the model directly; no turn
was committed. Probe scripts were scratch, not committed.

| Wording | Weather | Self-start offer | Notes |
|---|---|---|---|
| Trailing permission ("say so and that the user can ask…") | fails | no | "check a reliable weather service or app"; task never mentioned |
| Bare imperative ("you MUST say…") | names task | **yes** | "Would you like me to set that up for you?" — the offer this path cannot honor |
| Leading capability + both prohibitions | names task | no | 8/9 tool-needing requests correct |

The third was deployed. It still failed the weather question live.

## The probe was easier than production

The first two probes assembled with `core_memory=None` and no retrieval. The
live route loads both. The tell was in the deployed reply: "check a weather
service or app **on your iPhone**" — core memory talking. A probe that omits
core memory and retrieval will approve a wording that does not work.

Re-probed through the real assembly inputs (core memory loaded via
`core.served`, retrieval via `retrieval.search`), against four real-time
questions:

| Wording | Violations |
|---|---|
| Deployed (leading capability) | 2 / 4 — weather and bitcoin price both fell back to "check a service" |
| Naming the categories explicitly | 1 / 4 — survivor answers from retrieved memory rather than refusing |

The surviving case is the model reporting stale weather from a retrieved
memory and labelling it as such. That is different behavior, not this failure.

## Final wording, live

Deployed, then the original question three times through `POST /chat`:

```
run 1: I cannot check live weather data in this turn. Please ask for this to
       be run as a durable task to get the current weather in Seoul.
run 2: I cannot check the weather in this turn. You can ask for this to be run
       as a durable task to get the current weather in Seoul.
run 3: I cannot provide real-time weather data in this turn. Please ask for
       this to be run as a task to fetch the current weather in Seoul.
```

3/3 name the task route, none redirect the user elsewhere, none offer to start
the task. Control questions a task would not help (a memory recall, a
concept explanation) were unaffected across every probe.

## State after

`sh deploy/check-nous.sh`: worker alive, 0 crashes, queue empty. Status remains
`degraded` from 3 dead jobs dated 2026-08-06, which predate this work and are
untouched. Suite 647 passed, `ruff check` and `ruff format --check` clean.

## What this does not establish

The guarantee is probabilistic. One relapse in nine appeared in the earlier
round, and nothing here makes the model's compliance structural — an
infrastructure-side guarantee would mean post-processing model output, which
was declined as a larger change. `tests/unit/test_context.py` pins the clause's
properties so a future edit cannot silently drop one, but no test can pin the
model's obedience.
