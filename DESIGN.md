# Design

One Python asyncio process runs the Factory v1 relay and stage loop. SQLite persists orders,
replies and release history. Each app version has its own process. Paths below are relative
to `src/harness/` unless stated otherwise.

## Front door

`frontdoor/relay.py` long-polls the relay and handles messages in background tasks so a build
can run while deliveries arrive. `frontdoor/dispatch.py` stores messages for replay, answers
`describe` and `order_status`, accepts `submit_order` once per run and order ID, and routes
`deliver` to the current product. A change order installs a traffic gate before work starts.

## Discovery and mold

`discovery/interview.py` asks the client's suggested questions, plans follow-ups and probes
gaps against policy text. The harness exports the questions and answers with IDs to
`conversations/` in this repository. After Larkspur run 1 built without tool definitions,
discovery began waiting for a nonempty factory tool list. Temporary interview and policy
failures trigger retries. After run 2 reused stale code, `stages/new_product.py` began removing
the previous generated app and test files before a fresh build.

`discovery/mold.py` combines the order, interview and policies. It requests source IDs,
named parameters, explicit defaults with reasons, decisions with rationales and worked examples.
The product repository holds the interview, machine-readable mold and rendered review copy.
The model can omit evidence, so review these before release. Versioned policy data lets the
app change a threshold without rewriting code that already reads it.

## Build and routing

The planner uses tool schemas and sample reads to define facts, customer text classifications,
plans and action mappings. Missing practice samples can come from the client's earlier traffic
or read-only probes using related IDs. The builder writes the gatherer, decision function and
tests while an examiner generates checks from the mold and interface.

`stages/router.py` sends planning, building, changes and product readings to Claude Opus 5.5
(Claude Code CLI) and the examiner to gpt-6.3-astra (Codex CLI), a different model family, for a
second opinion; each falls back to the other. Both run as prompt-only calls in an empty folder,
so the builder isolation from the checks repository is unchanged. Earlier runs used free and
metered HTTP providers (RESULTS.md). The ledger records stage results, tokens,
elapsed time and reported cost. README.md lists model defaults and RESULTS.md compares runs.

## Checks and release

The [holdout checks repository](https://github.com/tahirmohammedaman/trp2-week2-holdout-checks)
is separate from product repositories. Builder tests mount only the product read-only with
networking disabled. The gate mounts the checks and runner separately. The examiner retries
uncovered rules and audits expectations. The runner compares two decision plans when a check
expects money or a nonzero approval amount. Feedback includes counts, rule IDs, failure types
and crash diagnostics. The repository's `scripts/plant_bugs.py` records which checks catch
mutations in copies of the decision code.

The default gate requires all checks marked as examples and 85% overall. When retries run out,
the best complete build can ship with a recorded waiver. Set `HARNESS_GATE_WAIVER=0` to block
that path. In Larkspur run 4 a waiver at 2/16 preceded 311 handled replies with zero actions
(see CLAIMS.md, gap 12).

## Deployment, traffic and changes

`deploy/supervisor.py` starts the candidate on a separate port and checks health before
`traffic/router.py` switches traffic. Each delivery is keyed by run, product and request ID.
Repeats reuse stored answers. Delivery exports record the serving version and timestamps.
The runtime saves decisions in a shared product database, sends keyed writes and holds plans
that require approval. It uses ticket open time for policy selection when available.

During a change, earlier virtual times continue to the live app. Deliveries at or after the
effective time wait up to 75 seconds, subject to deadline, then can defer. `stages/change.py`
versions policy data and requests a patch for structural changes. Regression and smoke checks
can restore the old decision code while retaining new parameters. After switching, the router
releases waiting deliveries, the previous process drains for 150 seconds and the harness reports
the change live. Full checks for the new policy run afterward. Release commits link to ledger
rows by run, product, order and hash.

After restart, `pipeline.py` restores live apps and queued orders. Discovery may repeat.
Interrupted builds and changes cannot resume mid-stage. Deferred work still needs a running
app and valid world access.
