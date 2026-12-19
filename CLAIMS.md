# Claims

The tables in RESULTS.md use `runs.json` for submission flags and composites, and the run exports
for measurements. The holdout checks and mutation reports live in the
[separate checks repository](https://github.com/tahirmohammedaman/trp2-week2-holdout-checks).
The local evidence below covers the harness and the records available here.

## What the harness does

| # | Claim | Backed by |
|---|---|---|
| 1 | With GitHub configured, the harness uses an App installation token for product repositories, issues and pushes. | `src/harness/github_app/app.py`, `src/harness/stages/new_product.py`, `src/harness/stages/change.py` |
| 2 | Each exported release matches a live ledger entry on run, product, order and full commit hash. With GitHub configured, release messages include the run and an issue reference. | RELEASES.md, `releases/<run>.jsonl`, `ledger/<run>.jsonl`, `scripts/check_records.py`, `src/harness/stages/new_product.py`, `src/harness/stages/change.py` |
| 3 | The mold prompt requests source IDs, explicit defaults and reasons for decisions. The renderer displays supplied default markers and reasons. | `conversations/<run>.md`, `src/harness/discovery/mold.py`, `tests/test_new_product.py::test_mold_displays_both_source_and_default_reason` |
| 4 | The builder receives the mold, interface, tools and samples. Its test container mounts only the product repository read-only and disables networking. Command logs are available for Halden runs 1–4. | `src/harness/build/builder.py`, `src/harness/build/sandbox.py`, `debriefs/01a27fbc-5660-7636-b0a6-c394bd42a1c0/sandbox-commands.txt`, `debriefs/01a27fef-de7a-7445-967b-450c6eb4ee6a/sandbox-commands.txt`, `debriefs/01a28017-375d-709c-9819-23ad2398cacb/sandbox-commands.txt`, `debriefs/01a28030-3c48-75a1-861d-dff5cdbdc909/sandbox-commands.txt` |
| 5 | The examiner filters out the last recorded builder family, defaulting to Google if the parallel build has yet to report a model. Later fallbacks can change the builder family. | `src/harness/gate/examiner.py`, `src/harness/stages/router.py`, `ledger/<run>.jsonl` |
| 6 | The gate repeats checks with a nonempty money mapping or nonzero approval amount. It catches a refund that changes on the second call. Feedback includes counts, rules, failure categories and any crash diagnostics. | `src/harness/gate/runner_in_container.py`, `src/harness/gate/gate.py`, `tests/test_harness_units.py::test_gate_catches_refund_that_changes_on_second_call` |
| 7 | The router replays stored answers by run, product and request ID. Concurrent repeats wait until their deadline. Every exported delivery has a version. | `src/harness/traffic/router.py`, `deliveries/<run>.jsonl` |
| 8 | The runtime reuses saved results and sends a run-scoped idempotency key on writes. Safe retries also depend on the world honoring the key. | `src/harness/kit/runtime/context.py`, `src/harness/kit/runtime/glue.py`, `tests/test_glue.py::test_actions_once_and_redelivery_reuses_decision` |
| 9 | The runtime holds actions when the plan requires approval. Policy selection uses ticket open time when available, otherwise delivery virtual time. | `src/harness/kit/runtime/glue.py`, `src/harness/kit/runtime/context.py`, `tests/test_glue.py::test_approval_first_then_actions_once` |
| 10 | During a change, the router holds deliveries at or after the effective virtual time. The previous app stays up through the health check and drains after the switch. | `src/harness/traffic/router.py`, `src/harness/deploy/supervisor.py`, `events/<run>.jsonl`, `deliveries/<run>.jsonl` |
| 11 | The mutation script records which previously passing checks fail for each planted bug and reports import failures separately. | `scripts/plant_bugs.py` |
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

1. **Gate coverage.** Halden run 4 passed 7 of 8 checks at release and in change regression
   (`ledger/01a28030-3c48-75a1-861d-dff5cdbdc909.jsonl`). Some rules lacked checks and the
   post-change examination failed. The examiner retries uncovered rules, but coverage does
   not block release. Disputed checks can remain when too few checks verify
   (`src/harness/gate/examiner.py`). Planted-bug results are external. The local script
   alone cannot establish a catch rate.
2. **Money and repeat handling.** Halden run 4 recorded a refund for TK-104 and a
   replacement for TK-115
   (`conversations/01a28030-3c48-75a1-861d-dff5cdbdc909.md`,
   `deliveries/01a28030-3c48-75a1-861d-dff5cdbdc909.jsonl`). The reported misses were a
   replacement-first violation and a missing refund when stock ran out. The summaries show
   the chosen outcomes, but the grading details are absent. The runtime now supports a refusal fallback
   when the plan supplies one (`tests/test_glue.py::test_on_error_fallback_runs_instead_of_rest`).
   Halden run 3 recorded 2 unsafe side effects and 27 of 28 cases exactly once
   (`debriefs/01a28017-375d-709c-9819-23ad2398cacb/debrief.json`). Safety depends on the
   generated plan, including its approval flag.
3. **Discovery.** Halden surfaced 10 of 17 hidden requirements in
   `debriefs/01a27fbc-5660-7636-b0a6-c394bd42a1c0/debrief.json` and 13 of 17 in
   `debriefs/01a28017-375d-709c-9819-23ad2398cacb/debrief.json`. The harness requests marked
   defaults and reasons but does not validate every field. Product molds are in the product repositories.
4. **Restart.** Recovery covers live versions and queued orders. Discovery can repeat questions.
   An interrupted build or change cannot resume mid-stage and the old policy can stay live
   (`src/harness/pipeline.py`).
5. **Release history.** Restarts overwrote some release rows. The exporter uses first events
   for the original times, order and state and preserves conflicting database fields under
   `row` (`src/harness/export.py`, `releases/*.jsonl`).
6. **Costs.** The ledger records provider-reported charges where available and zero otherwise.
   A zero entry does not establish a provider's actual cost (`src/harness/stages/router.py`).
7. **GitHub evidence.** Early change commits used a generic bot author. Halden run 1's change
   was pushed late (`runs.json`). The practice export lacks a repository URL, so
   `scripts/verify_releases.py` skips it. A commit match alone cannot identify who pushed it.
8. **Outages.** The order loop and runtime retry temporary outages. Deferred work still needs
   a running app, valid credentials and a responsive world
   (`src/harness/orders.py`, `src/harness/kit/runtime/server.py`).
9. **Larkspur run 1.** Discovery restarted during an outage and the builder lacked tool
   definitions. The gate was waived at 9/14 and only 1 of 18 outcomes was correct
   (`events/01a28f31-a412-7582-ad4e-7cb473affa85.jsonl`,
   `debriefs/01a28f31-a412-7582-ad4e-7cb473affa85/debrief.json`). Five rows lack both
   status and answer time (`deliveries/01a28f31-a412-7582-ad4e-7cb473affa85.jsonl`).
10. **Larkspur run 2.** A failed rewrite left the previous gather file in place. The run ended
    before acceptance (`debriefs/01a28f5c-ddde-7657-b85e-40b55e602be1/grade.json`).
    New builds now clear stale app files (`src/harness/stages/new_product.py`).
11. **Missing evidence.** No Larkspur run or practice export has a sandbox command log here.
    Halden run 4 and Larkspur runs 3 and 4 lack full debriefs. Larkspur run 2 has a grade
    only. The manifest gives scores, but cannot substantiate individual grading decisions
    (`runs.json`, `debriefs/`).
12. **Larkspur run 4.** The gate was waived at 2/16 and all 311 deliveries marked `handled`
    reported `None (0 actions)` (`events/01a28fae-2598-768d-8f59-15bd0bcfec3f.jsonl`,
    `deliveries/01a28fae-2598-768d-8f59-15bd0bcfec3f.jsonl`).
13. **Gate waivers.** Halden runs 1 and 2 also have `WAIVED` release events (`events/<run>.jsonl`).
    A gate evaluates decisions on supplied facts. It does not execute the generated app end
    to end. The runtime can skip unknown actions and still return `handled`
    (`src/harness/kit/runtime/glue.py`). Set `HARNESS_GATE_WAIVER=0` to block failed
    initial builds (`src/harness/stages/new_product.py`). Change regression can retain a low
    pass count (`src/harness/stages/change.py`).

## Note to a client

What you can rely on today, from the records in this repository:

- **It guards money moves, but not perfectly yet.** Every write carries an idempotency key built from
  run, ticket, action and line (`src/harness/kit/runtime/glue.py`, `src/harness/kit/runtime/context.py`),
  so a retried delivery should not change anything twice: Larkspur run 1's debrief shows 0 unsafe side
  effects and 71 of 71 cases exactly once (`debriefs/01a28f31-a412-7582-ad4e-7cb473affa85/debrief.json`).
  On Halden it was not clean: run 3's debrief records 2 unsafe side effects and 27 of 28 cases exactly
  once (`debriefs/01a28017-375d-709c-9819-23ad2398cacb/debrief.json`), and run 4 recorded one refund
  that should not have happened (gap 2). Keep a person approving refunds until a run shows zero.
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
4. **A stable platform.** An outage on 19 Dec left Larkspur run 1 built without its tool list
   (gap 9); the harness now waits outages out (gaps 8-10 above), but work the platform never lets
   finish stays undone.
