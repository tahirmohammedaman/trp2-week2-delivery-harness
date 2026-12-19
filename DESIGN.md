# Design

The harness takes a client's order through Sim Hours' Factory contract v1, finds out what the client's
people know, writes a mold, has a builder agent write the app, gates it on checks the builder never
sees, deploys it next to the version before it and serves its live traffic. One Python 3.12 asyncio
process (`harness serve`), SQLite in WAL mode for state, one OS process per released app version.

## Front door (`src/harness/frontdoor/`)

Sim Hours reaches the harness over the **relay** (`relay.py`): the harness long-polls
`endpoint_inbox_next` with 4 pollers (the relay's limit), acks, handles each item in a background
task and replies with `endpoint_reply`, so a slow item never blocks the next poll. Items are stored
in `relay_items` before handling; a retried message id gets the stored answer. `dispatch.py` routes
the four tools:

- `describe`: contract version "1", name, version.
- `submit_order`: idempotent on (run_id, order_id), because every run reuses the same order id. A
  `new_product` order is accepted at once and the stage loop starts in the background; a `change`
  order closes the traffic gate for the product *before* anything else runs (see change-over). A
  world URL that does not start with `https://` (Check contract) is marked synthetic and never called.
- `order_status`: state, stage, note and `release` as a string.
- `deliver`: handed to the traffic channel (below).

The transport sits behind the dispatcher, so an HTTPS front door is a second adapter over the same
`dispatch.handle(item)`.

## Discovery and the mold (`src/harness/discovery/`)

`interview.py` reads `view` (people, roles, suggested questions) and the policy pages, then asks the
people through `ask_person` in rounds: each person's suggested questions word for word; a planned
round (one topic per question, naming the rule, asking for numbers, boundaries, order of deductions,
statuses, worked examples, scheduled jobs and kinds of request); follow-ups on gaps and contradictions;
then each policy rule title nobody has stated yet and each topic a person offers ("ask me about ..."),
and one closing question per person. At most 57 questions (the world refuses past 60). Every question
and answer is stored with an id (Q01 ...) and exported to `conversations/<run>.md`.

`mold.py` turns the log, the request and the policy text into `mold.json` + `MOLD.md` in the product
repo: rules with every number written as a named param, params with value, unit, sources (question
ids) and `default: true` plus a reason where nobody answered, decisions (order of checks, deductions,
rounding, boundaries, approval threshold and rejected path, statuses, replies) each with sources and
reason, worked examples, delivery kinds and scheduled jobs. Policy numbers are data
(`policy/policies.json`, one entry per policy version with `effective_from`), so a change that only
moves a number never touches code. `principles.py` holds the reading of policy wording that the mold
writer, the builder and the examiner share (a customer's choice is offered, not made; ordered
remedies; one money movement per kind per case; scheduled work is computed, never handed off).

## Stages and routing (`src/harness/stages/`)

`new_product.py` runs analyse (discovery + mold) -> plan -> implement + examine in parallel -> gate ->
deploy -> release. `router.py` holds the routing table as data: for each stage a list of providers
tried in order, each a free tier or the cohort's metered key, with per-stage timeouts. Every model
call writes a ledger row (stage, harness, model, tokens, cost, start, end, outcome, commit). Why the
routes look as they do, and each change with its measured effect, is in RESULTS.md.

Before planning, `common.py` samples reads on the practice copy. For a tool without a successful
sample, `new_product.py` adds up to three distinct answer shapes from the same client's earlier
products. For a read still missing a sample, `probe_live_siblings` tries the app token if the tool
takes a single required entity ID. Both probes can derive a subscription ID like `LRS-1` from an
order ID like `LRO-1`. A successful sample records the substitution in `id_formed_from`. The probes
skip tools whose schema includes `idempotency_key`, the marker for a write.

- **Plan** fixes the interface between the parts: `facts_schema`, `reading_schema`, `plan_schema`
  and `action_tools` (each plan action type -> one world tool, its arguments and an idempotency key
  recipe from stable ids).
- **Implement**: the builder agent writes `app/gather.py` (world reads -> facts), `app/decide.py`
  (pure: facts, reading, policy -> plan) and `tests/test_decide.py`, one file per call. Its tests
  run in podman with only the product repo mounted read-only and `--network=none`; every container
  command line is saved to `var/runs/<run>/sandbox-commands.txt`.
- **Examine**: the examiner writes holdout checks from the mold, on a different model family from
  the one that built the app, one call per group of rules, then a second model audits them.

## Checks and the gate (`src/harness/gate/`)

Checks live in a separate repository (`trp2-week2-holdout-checks`, one folder per product). The
builder's prompt holds the mold, the interface, the tool list and sample world answers, never a path
to the checks; its sandbox mounts only the product repo. The gate runs the checks in a second
network-less container that mounts the candidate read-only, the checks read-only and the runner.
Each check is (facts, reading, policy version) -> expected outcome, status, approval, money per
action type and action types; money-moving checks run twice and must give the same plan. The
builder gets back only rule ids and failure categories (`feedback_for_builder`), never a check's
inputs or expected values. A release needs every people-given example to pass and at least 85% of
the examiner's checks; past the build budget the best candidate is released with its failures
recorded (`release/<version>.json` and `gate-records/` in the checks repo). `scripts/plant_bugs.py`
plants bugs in a released `decide.py` (boundary flips, truncation for rounding, disabled guards) and
records which checks catch each one, in the checks repo under `planted-bugs/`.

## Product runtime (`src/harness/kit/`, vendored into each product repo as `runtime/`)

The same for every client. `glue.py` runs each delivery: the saved decision for its subject first (a
re-delivery under a new request id gets the same decision); otherwise gather -> the reader model on
the customer's text (a fixed schema, no tools, text wrapped as data, embedded instructions reported
and ignored) -> decide with the policy in force **when the ticket was opened** -> save the decision
-> execute the plan's actions. Each write goes through `ctx.act(tool, args, key)`: at most once per
key, the key built from run, ticket, action and line (never a request id or a version) and sent to
the world as `idempotency_key`. An action may carry `on_error`, run instead of the rest when the
world refuses that step (a replacement out of stock -> the refund). Money above the approval limit
is parked behind `teamchat_request_approval`; only an `approval.decided` event (webhook, or a poll of
the approval after 20 s) releases it, once per approval id, and an event that arrives before the hold
is written is kept and reconciled. Scheduled jobs (`schedule.*`) take the same path with a subject
built from the job and its period. All versions of a product share one state database. After the old
version drains, a conditional update lets one version claim each unfinished request.

## Operating through platform incidents

Paths here are relative to `src/harness/`. Each world request has a 30-second limit by default,
including session setup and reading the response. Both `world/mcp_http.py` and
`kit/runtime/mcp_http.py` retry temporary failures with jittered exponential backoff. The base
delay doubles from 1 to 30 seconds. A longer `Retry-After` takes precedence, in seconds or as an
HTTP date. The 130-second client in `traffic/router.py` talks to the local app.

A closure notification or error stops world calls for that run. A rejected or expired world token
stops calls using that token. The harness and product share these markers across restarts
(`world/client.py`, `traffic/router.py`). Without a signal, they rely on the supplied expiry time.
The shared relay stays available for other runs. After a relay 401, `frontdoor/relay.py` waits
30 seconds and polls again.

`frontdoor/dispatch.py` saves an order before scheduling its build. On restart, `pipeline.py`
reinstates queued change gates, restores live apps and starts accepted orders that have yet to enter
a stage, provided access is still valid. A new product interrupted in discovery or waiting for the
world starts discovery again. It can repeat questions. An interrupted build or change cannot resume
mid-stage, so the previous policy can remain live.

During an outage in Larkspur run 1, the builder had no tool list and guessed the tool names.
In `discovery/interview.py`, a timeout or server error after retries stops the interview without
saving the error as an answer. A person's refusal is still recorded. The same outages during
`tools/list` in `world/client.py` or `policy_list` and `policy_read` in `stages/common.py` stop
discovery. The build requires a nonempty factory tool list even if the app token is refused before
the shift. `orders.py` waits and retries the new-product pipeline for up to 45 minutes by default.
It can restart the whole pipeline even if only `mark_build_complete` failed.

Larkspur run 2 kept run 1's `app/gather.py` when the builder's replacement failed to parse.
The repository belongs to the client across runs. After preparing it and before committing the
mold, `stages/new_product.py` removes `app/gather.py`, `app/decide.py`, `app/handlers.py` and
`tests/test_decide.py`. The builder can then detect a missing file and try writing it again.

`traffic/router.py` retries deliveries the local app never acknowledged. Once the app accepts one,
`kit/runtime/server.py` can answer `deferred` at the deadline and keep working. After 45 minutes
of active retries, it revisits unfinished work after a five-minute wait or on restart. Saved
decisions and keyed writes let it finish a ticket without repeating a refund. A deliberate approval
hold follows the approval path. Completion needs a running app, valid access and a working handler.
Existing releases keep the runtime they shipped with.

## Deployment and the traffic channel (`src/harness/deploy/`, `src/harness/traffic/`)

`supervisor.py` copies a release into `products/<product>/releases/<version>/`, starts it as its own
process on a free local port with the run's app token, waits for `/health`, then switches traffic.
`router.py` is the traffic channel: (run, product, request_id) is the key; a repeat gets the stored
answer and a repeat in flight waits for the first. Every answer records `served_by_version` and is
exported to `deliveries/<run>.jsonl`. Webhooks are deduplicated on webhook id and routed to the live
version (queued while none is live).

After a harness restart, each open run's live version is started again on its port and traffic points
at it (`deploy.restored`, `traffic.restore`); the release record is left as it was. The release
records in `releases/` are built from the event log (first `deploy.healthy`, `traffic.switch`,
`release.marked` or `release.change_live` for each version), which is append-only; the table in the
harness database is only the current state. Release commits are pushed by the GitHub App with retries
(`release.pushed`, `release.push_failed`), and `scripts/verify_releases.py` checks that each one is in
its product repository.

## How a change goes live (`src/harness/stages/change.py`)

1. `submit_order(kind=change)` closes the gate at once: deliveries whose virtual time is at or after
   the change wait for the new version (up to 75 s of a 120 s deadline, then `deferred` and finished
   by the new version). Earlier tickets keep flowing to the old version.
2. A fast model turns the change text into a mold diff (param changes, new params, rule text), which
   becomes policy version N+1 with `effective_from` = the change's virtual time. If decide already
   reads every changed param, the change is data only; otherwise the builder patches `decide.py`
   with search/replace blocks and a regression gate rejects a patch that crashes or passes fewer
   checks than the release.
3. The new version starts beside the old one; traffic switches; held deliveries are released; the
   old version drains for 150 s and stops; `report_change_live` is sent. The commit, the issue and a
   ledger row are written for the change like for the first release.

Because the policy is chosen by when a ticket was opened, a ticket opened before the change keeps the
old rules even when it is re-delivered or approved after the switch, and is finished by the new
version from the shared database.
