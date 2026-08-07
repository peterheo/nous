# Gmail listings read the primary category only (2026-08-07)

Live verification of the operator-directed narrowing of
`mcp.gmail.list_messages`, deployed 17:19 UTC.

## Deploy

```
17:19:44  docker compose up -d --build nous
17:19:56  mcp_drift_detected  list_messages
          old 56aefdd6…  (the 2026-08-06 envelope repair)
          new 361a7ba8…
17:2x     mcp ack gmail list_messages → acked_snapshot_sha256 361a7ba8…
```

`get_message` did not drift, which is the expected shape: its description was
untouched. No `mcp_policy_reverted` accompanied the drift — the Gmail tools
carry no non-default policy to revert, so `confirmation_policy: "always"` held
throughout and the listing still parked.

## Task `task_0f362da9`

Goal: *"List my 12 most recent emails. For each one report the subject and its
label_ids exactly as the tool returned them."* The goal asks for `label_ids`
because they are the only field in the projection that reports Gmail's own
categorization, so the observation can be checked against the request we sent
rather than against a claim the model makes about it.

Parked for confirmation as every MCP tool does, confirmed, then:

| | |
| --- | --- |
| status | completed |
| steps | 3 |
| tool calls | 1 |
| revisions | 0 |
| failures | 0 |

Twelve results. Eleven carry `CATEGORY_PERSONAL`; none carries
`CATEGORY_PROMOTIONS`, `CATEGORY_SOCIAL`, `CATEGORY_UPDATES` or
`CATEGORY_FORUMS`.

## The twelfth result is the reason for the query's form

Result 3 — *"Your overdue tasks"* — came back with
`["UNREAD", "SENT", "INBOX"]`, no `CATEGORY_*` label at all. Gmail never
categorized it.

That is exactly the message `category:primary` would have dropped, and it is
why the bridge states primary as the complement of the four bulk categories
rather than as the positive term. The argument for the negative form was made
before the code was written; this run is the observation that it was not
hypothetical. Uncategorized mail is not rare on this mailbox — it was 1 in 12
on an unfiltered listing.

## Not verified here

The OR-binding case. `-category:promotions from:a OR from:b` returning
promotions from `b` is held by
`tests/contract/test_provider_bridges.py::test_a_gmail_listing_reads_only_the_primary_category`
against the fake provider, not against Google. Reproducing it live would need
a mailbox seeded on both sides of the disjunction, which is not worth arranging
for a parenthesization whose failure mode the contract test already pins.
