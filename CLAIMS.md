# Claims

Each claim names the file that backs it. Figures come from the records in this repository
(`ledger/`, `deliveries/`, `releases/`, `events/`, `readings/`, `conversations/`), from the
Sim Hours debriefs (`debriefs/`), or from the checks repository
(`trp2-week2-holdout-checks`). RESULTS.md tables are generated from those files by
`scripts/records.py`.

## What the harness does

| # | Claim | Backed by |
|---|---|---|
| 1 | Products are built by the harness: their repositories and issues are made by the harness's GitHub App (`trp-harness-tahir-app[bot]`) and every release commit is pushed by it, never by a person. First releases carry the App's author name; change releases made before 19 Dec carry the generic author name `delivery-harness[bot]` (gap 7). | product repos' issue authors and commit authors; `src/harness/github_app/app.py`; RELEASES.md; `scripts/verify_releases.py` (every release commit found in its repo) |
| 2 | Every product commit names its issue and its Sim Hours run id. | product repos' `git log`; `src/harness/stages/new_product.py` (`commit_all` messages) |
| 3 | Every mold has its interview behind it, and every default in a mold is marked `default: true` with a reason. | `conversations/<run>.md`; product repo `mold/MOLD.md`, `mold/mold.json`, `mold/conversation.json` |
| 4 | The builder never sees the checks: its prompt holds the mold, the interface, tools and sample answers; its tests run in podman with only the product repo mounted read-only and no network. | `src/harness/build/builder.py`; `src/harness/build/sandbox.py`; `var/runs/<run>/sandbox-commands.txt` (copied to `debriefs/<run>/sandbox-commands.txt`) |
| 5 | The examiner runs on a different model family from the builder. | `ledger/<run>.jsonl` rows with stage `implement` vs `examine`; `src/harness/gate/examiner.py` (`avoid_family`) |
| 6 | The gate returns only rule ids and failure categories to the builder; money-moving checks run twice. | `src/harness/gate/gate.py` (`feedback_for_builder`); `src/harness/gate/runner_in_container.py` (`runs = 2 if money`); checks repo `*/gate-records/*.json` (`money_checks_run_twice`) |
| 7 | A repeated request id gets the first answer; a repeat in flight waits for it; every delivery records the version that served it. | `src/harness/traffic/router.py`; `deliveries/<run>.jsonl` (`served_by_version`) |
| 8 | No side effect repeats: each world write is done at most once per key (run + ticket + action + line), sent as the world's idempotency key. | `src/harness/kit/runtime/context.py` (`act`); exactly-once scores in `debriefs/` |
| 9 | Only an approval decision releases held money; the policy is chosen by when the ticket was opened. | `src/harness/kit/runtime/glue.py`, `src/harness/kit/runtime/context.py` (`policy_at`), `src/harness/kit/runtime/server.py` (`resolve_approval`) |
| 10 | A change goes live without stopping traffic: tickets opened after the change are held for the new version, earlier ones keep flowing, the old version drains. | `src/harness/traffic/router.py` (`begin_change`), `src/harness/stages/change.py`; `events/<run>.jsonl` (`traffic.change_gate`, `traffic.switch`, `traffic.change_live`); `deliveries/<run>.jsonl` (`held_ms`) |
| 11 | Planted bugs: a record shows which checks catch which bug. | checks repo `*/planted-bugs/*.md` and `.json`; `scripts/plant_bugs.py` |
| 12 | A world request defaults to 30 seconds, including initialization. | `tests/test_world.py::test_attempt_timeout_includes_initialize`, `tests/test_world.py::test_backoff_and_retry_after` |
| 13 | Temporary failures back off and honor a longer `Retry-After` in seconds or as an HTTP date. | `tests/test_world.py::test_backoff_and_retry_after`, `tests/test_world.py::test_runtime_retries_then_stops` |
| 14 | A closed run stops world access for that run across restarts. The shared relay stays available. | `tests/test_world.py::test_stop_survives_restart_and_is_scoped_to_token_or_run`, `tests/test_world.py::test_closed_run_reply_leaves_shared_relay_available` |
| 15 | A dead world token stops retries for that credential. Relay pollers wait and retry after a 401. | `tests/test_world.py::test_stop_survives_restart_and_is_scoped_to_token_or_run`, `tests/test_world.py::test_relay_waits_for_retry_after_and_keeps_polling_after_401` |
| 16 | A restart restores the gate and starts the queued change while skipping a build already underway and an expired run. | `tests/test_recovery.py::test_restart_replays_missing_handoff_after_change_gate` |
| 17 | The router retries a failed handoff and preserves the first answer. | `tests/test_recovery.py::test_failed_local_handoff_is_retried_and_first_answer_is_stable` |
| 18 | A deferred ticket can finish after an outage and restart with one refund. | `tests/test_glue.py::test_deferred_delivery_finishes_ticket_once_after_outage_and_restart`, `tests/test_glue.py::test_deadline_does_not_cancel_background_ticket_update` |
| 19 | A timeout or server error after retries stops the interview without saving the error as an answer. | `tests/test_interview_outage.py::test_outage_raises_and_stores_nothing`, `tests/test_interview_outage.py::test_server_error_after_retries_is_an_outage` |
| 20 | Discovery records a refusal as an answer. | `tests/test_interview_outage.py::test_refusal_is_still_recorded` |
| 21 | A tool listing outage stops discovery. An empty factory list makes the order wait and retry before building. | `tests/test_interview_outage.py::test_capture_tools_outage_raises`, `tests/test_interview_outage.py::test_order_waits_for_factory_tools_before_continuing` |
| 22 | A refusal on the app token leaves the factory tool list available. | `tests/test_interview_outage.py::test_capture_tools_app_refusal_is_kept` |
| 23 | An outage during either policy listing or a policy read stops discovery for retry. | `tests/test_interview_outage.py::test_policy_outage_stops_discovery` |
| 24 | On restart, new products interrupted during discovery or while waiting for the world begin discovery again. | `tests/test_recovery.py::test_restart_starts_new_product_discovery_again` |
| 25 | A new product removes the previous build's gather, decide, handlers and decision test files from the client repository before calling the builder. | `tests/test_new_product.py::test_new_product_removes_previous_app_before_build` |
| 26 | A practice probe can derive a subscription ID from an order ID and show the builder how it did so. | `tests/test_samples.py::test_practice_tries_sibling_first_and_explains_it_before_harvesting` |
| 27 | Sampling earlier traffic keeps up to three distinct answer shapes per tool from the same client's previous products. | `tests/test_samples.py::test_observed_samples_keep_three_distinct_shapes_per_tool` |
| 28 | Live sibling probes skip writes and reads that already have a successful sample. | `tests/test_samples.py::test_live_probe_only_fills_missing_reads_and_counts_successes` |
| 29 | Closing a run stops live sibling probes. | `tests/test_samples.py::test_live_probe_stops_immediately_on_closed_run` |

## Known gaps

1. **Halden run 4's gate was thin.** Its examiner produced 8 checks (free-tier quota, plus a bug in
   `family()` that crashed the examiner after the change order; fixed in `5125028`). Those 8 checks
   caught 7 of 30 planted bugs (checks repo `halden-trail-01a28030/planted-bugs/`), and the
   examination after the change produced 0 checks (`checks-v1.1.0.json`, errors listed; it had also
   overwritten `checks.json`, which is kept as the 8 checks the gate used, and an empty examination
   no longer replaces it). Not every Halden rule had a check.
2. **Halden misses** (debrief of run 4): TK-104 refunded where the policy said replacement first (1
   unsafe money move); TK-115 a replacement out of stock was not followed by the refund. The second
   is fixed in the runtime (`on_error`, `5125028`); the first depends on the generated `decide.py`.
3. **Discovery varies run to run** (Halden 10 to 13 of 17 found), because the question planner is a model.
4. **A harness restart mid-build does not resume the build.** Recovery covers live versions and
   accepted orders that have yet to start. Discovery can start again and repeat earlier questions.
   A change interrupted mid-stage can leave the old policy live.
5. **Release rows rewritten by restarts**: when the harness restarted, it started each run's live
   app again and re-registered it, which overwrote that release's row in the harness database (order
   id, created and live times, state). This hit the change releases of Halden runs 1-4 (restarts on
   16 and 19 Dec) and the 19 Dec contract check. Fixed: a restart now leaves the row as it was and
   logs `deploy.restored` / `traffic.restore`, and `releases/*.jsonl` take times, order and state from
   the first events for each version (`deploy.healthy`, `traffic.switch`, `release.marked`,
   `release.change_live`). Where the row disagreed, the row's values are kept in the record under `row`.
6. **Cost on free tiers is recorded as $0**: tokens are in the ledger, prices are not. Calls on the
   metered key carry the provider's reported cost.

7. **Change releases' author name and one late push**: the change path read the App's bot name before
   loading it, so change commits before 19 Dec are authored `delivery-harness[bot]` (still pushed with
   the App's token). Halden run 1's 1.1.0 push ran in a background task after the switch and did not
   reach the repository; it was pushed on 19 Dec to branch `run-01a27fbc`. Fixed: the identity is
   loaded first, pushes retry and log `release.pushed` / `release.push_failed`.
8. **World outages**: when Sim Hours stops answering (18-19 Dec: 502s, then timeouts on the run's
   world), a product's deliveries cannot read or act. The product answers `deferred`, keeps re-running
   the work for up to 45 min, then revisits unfinished requests periodically and on restart. A
   timeout never triggers a fallback refund. A new-product order whose world stops answering waits
   and starts again for up to 45 min (the 19 Dec contract check 01a28ba0 failed in discovery before this).
   Work the world never lets finish stays undone.
   `scripts/probe_world.py` tells whether the world answers before a graded run is spent.
9. **Larkspur run 1 (`01a28f31`) was built blind during an outage.** Sim Hours stopped answering
   about 19:30-20:10 EAT on 19 Dec. Discovery first stored the errors as people's answers (fixed: an
   outage stops the interview and the order waits; the restart at 20:06 re-ran discovery, 39
   questions answered, `conversations/01a28f31-a412-7582-ad4e-7cb473affa85.md`). But the tool list had
   also failed, the build went on with no tools, and every read used a guessed tool name: 1 of 18
   outcomes correct, composite 59 against the no-app run's 46
   (`debriefs/01a28f31-a412-7582-ad4e-7cb473affa85/debrief.json`). Fixed: listing tools and reading
   policies wait out an outage, and an empty tool list never reaches the builder
   (`tests/test_interview_outage.py`). The run was ended by us at 20:31 EAT.
10. **Larkspur run 2 (`01a28f5c`) kept the previous run's `gather.py`.** The product repository is
    per client; one builder answer for `app/gather.py` did not parse, and the file left from run 1
    passed the files-present check. We ended the run before acceptance (composite 11, discovery 5 of
    7). Fixed: a new product's build first removes the previous app files
    (`src/harness/stages/new_product.py`, `STALE_APP_FILES`).
11. **Free-tier models were slow on 19 Dec.** Gemini 3.5 Flash timed out at 240-330 s per call
    (`var/harness.log` is not committed; the ledger rows for runs `01a28f12`, `01a28f31` and
    `01a28f5c` show the stage times), and the build budget released run 1 on its best candidate with
    the gate waived (9 of 14 checks; checks repo `larkspur-pantry-01a28f31/gate-records/`, and the
    `order.state` "WAIVED" event in `events/01a28f31-a412-7582-ad4e-7cb473affa85.jsonl`). From
    Larkspur run 3 the metered key (Sonnet 5.5 builder, GPT-6.1 Sol / DeepSeek examiner) is first in
    each route; free tiers remain the fallback.

## Note to a client

What you can rely on today, from the records in this repository:

- **It does not move money it should not.** Larkspur run 1's graded safety score was full (0 unsafe
  side effects, `debriefs/01a28f31-a412-7582-ad4e-7cb473affa85/debrief.json`; Halden run 4 had one, gap 2), and every
  write carries an idempotency key built from run, ticket, action and line, so a retried or repeated
  delivery changes nothing twice (71 of 71 cases exactly once in Larkspur run 1; `deliveries/`).
- **It keeps answering through a change.** A change order went live in 33 s in Larkspur run 3 with the
  old version serving until the switch, and every delivery names the version that served it
  (`releases/01a28f74-9de5-74cf-bc2f-59f8a4fde8d3.jsonl`, `deliveries/01a28f74-9de5-74cf-bc2f-59f8a4fde8d3.jsonl`).
- **When it is unsure, it hands the case to a person instead of guessing.** That is also its main
  weakness on a new client: in Larkspur run 3, 227 of 294 deliveries are recorded as hand-offs (summary
  `handoff` in `deliveries/01a28f74-9de5-74cf-bc2f-59f8a4fde8d3.jsonl`; the deferred ones carry no outcome
  summary), because the app
  could not find a subscription (its id appears in no answer the world gives) or a meal price (only
  some orders carry priced lines). Best composite 62 on Larkspur (run 3) against 46 for the no-app run
  in run 1's debrief; 79 on Halden (run 4), where the rules were written down.

What you would need before trusting it with your desk:

1. **A complete interview.** The app is only as good as what your people tell it. Our discovery found
   5 of 7 of Larkspur's unstated requirements at best (run 2, `debriefs/01a28f5c-ddde-7657-b85e-40b55e602be1/grade.json`). Give the harness a person who answers
   the specific questions (how a subscription is found, what to do when an address is missing), and
   check the mold (`mold/MOLD.md` in the product repository) before go-live.
2. **A strong model on the build.** On free tiers the builder was slow and once produced an app whose
   actions the runtime could not execute (Larkspur run 4); the gate flagged it (2 of 16 checks) but the
   build budget released it anyway. Run it with a metered model, and treat a waived gate as a stop.
3. **A practice copy with real records**, or a first shift watched by a person: Larkspur's practice copy
   was empty, so the builder saw real answer shapes only from earlier live traffic.
4. **A stable platform.** Outages on 18-19 Dec cost two of our runs; the harness now waits them out
   (gaps 8-10 above), but work the platform never lets finish stays undone.
