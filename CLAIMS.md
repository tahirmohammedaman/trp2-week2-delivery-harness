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
| 9 | Only an approval decision releases held money; the policy is chosen by when the ticket was opened. | `src/harness/kit/runtime/glue.py`, `context.py` (`policy_at`), `server.py` (`resolve_approval`) |
| 10 | A change goes live without stopping traffic: tickets opened after the change are held for the new version, earlier ones keep flowing, the old version drains. | `src/harness/traffic/router.py` (`begin_change`), `src/harness/stages/change.py`; `events/<run>.jsonl` (`traffic.change_gate`, `traffic.switch`, `traffic.change_live`); `deliveries/<run>.jsonl` (`held_ms`) |
| 11 | Planted bugs: a record shows which checks catch which bug. | checks repo `*/planted-bugs/*.md` and `.json`; `scripts/plant_bugs.py` |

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
4. **A harness restart mid-build does not resume the build**; only live versions are restored.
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
   the work for up to 45 min (safe, because decisions are saved and writes are keyed), and resumes
   unfinished work after a restart; a timeout is never taken for a refusal (no fallback refund). A
   new-product order whose world stops answering waits and starts again for up to 45 min (the 19 Dec
   contract check 01a28ba0 failed in discovery before this). Work the world never lets finish stays undone.
   `scripts/probe_world.py` tells whether the world answers before a graded run is spent.

## Note to a client

(written after the Larkspur Pantry run)
