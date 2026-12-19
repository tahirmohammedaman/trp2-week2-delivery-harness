"""new_product order: analyse (discovery + mold) -> plan -> implement + examine -> gate -> deploy -> release."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time

from ..config import settings
from ..deploy import supervisor
from ..discovery.interview import interview
from ..discovery.mold import make_mold, make_plan, mold_markdown, policies_from_mold
from ..build.builder import build
from ..gate.examiner import write_checks
from ..gate.gate import feedback_for_builder, run_gate
from ..github_app.app import GitHubApp, commit_all, init_repo, repo_name_for, slug
from ..store import store
from ..world.client import run_dir
from .common import KIT, probe_samples, probe_live_siblings, observed_samples, product_repo, read_policies, service_tools, vendor_runtime, write_json

log = logging.getLogger("new_product")
MAX_GATE_ROUNDS = int(os.environ.get("HARNESS_GATE_ROUNDS", "3"))
# wall-clock budget for implement + gate; past it the best candidate seen is released
BUILD_BUDGET_S = float(os.environ.get("HARNESS_BUILD_BUDGET_S", "1800"))
STALE_APP_FILES = ("app/gather.py", "app/decide.py", "app/handlers.py", "tests/test_decide.py")


async def run_new_product(pipe, order: dict, world: dict) -> None:
    run_id, order_id, pid = order["run_id"], order["order_id"], order["product_id"]
    run8 = run_id[:8]
    set_state = lambda *a, **k: pipe.orders.set_state(run_id, order_id, *a, **k)  # noqa: E731
    w = pipe.world(run_id, world)
    evidence = run_dir(run_id) / "sandbox-commands.txt"

    # ---- analyse: discovery -------------------------------------------------------------
    set_state("discovering", "discovery", "reading the world and asking the client's people")
    tools_all = (await w.capture_tools()).get("factory") or []
    tools = service_tools(tools_all if isinstance(tools_all, list) else [])
    policy_text = await read_policies(w, tools)
    log_rows = await interview(w, order, policy_text=policy_text, product_id=pid)
    corpus = (order.get("request_text") or "") + "\n" + policy_text + "\n" + "\n".join(r["answer"] for r in log_rows)
    samples = await probe_samples(w, tools, corpus)
    for tool, seen in observed_samples(pid).items():
        if not any(not g.get("error") for g in samples.get(tool, [])):
            samples[tool] = seen + samples.get(tool, [])[:1]
            log.info("samples: %s from earlier live traffic of this client (%d)", tool, len(seen))
    live = await probe_live_siblings(w, tools, samples)
    if live:
        log.info("samples: %s from the live world with sibling ids", live)

    # ---- analyse: mold ------------------------------------------------------------------------
    set_state("building", "mold", f"{len(log_rows)} questions asked; writing the mold")
    mold = await make_mold(order=order, log_rows=log_rows, policy_text=policy_text, tools=tools, product_id=pid)
    policies = policies_from_mold(mold)

    # ---- home: repo + first issue -----------------------------------------------------------
    gh = GitHubApp()
    repo = product_repo(pid)
    repo_name = repo_name_for(order.get("client_name") or pid, mold.get("product"))
    repo_url = None
    if gh.enabled:
        await gh.token()
        repo_url = await gh.ensure_repo(repo_name, f"{order.get('client_name')}: {mold.get('summary', '')}")
    await _prepare_repo(repo, gh, repo_name)
    # The repository is per client, so it holds the previous run's app. A new product is built from this run's
    # mold: drop the old app files, so a file the builder fails to write this time is written again, never inherited
    # (Larkspur run 2 kept run 1's gather.py, written with no tool list, when one builder answer did not parse).
    for stale in STALE_APP_FILES:
        (repo / stale).unlink(missing_ok=True)
    author =gh.author if gh.enabled else ("delivery-harness[bot]", "delivery-harness@users.noreply.github.com")
    write_json(repo / "mold" / "mold.json", mold)
    (repo / "mold" / "MOLD.md").write_text(mold_markdown(mold, log_rows))
    write_json(repo / "mold" / "conversation.json", log_rows)
    write_json(repo / "policy" / "policies.json", policies)
    write_json(repo / "world" / "tools.json", tools)
    write_json(repo / "world" / "samples.json", samples)
    vendor_runtime(repo)
    _write_readme(repo, mold, order)
    issue = await _issue(gh, repo_name, f"Mold v1 for {order.get('client_name')} (run {run8})",
                         f"Discovery asked {len(log_rows)} questions. Mold: `mold/MOLD.md`.\n\nSim Hours run: `{run_id}`\nOrder: `{order_id}`")
    sha = await commit_all(repo, f"Mold v1 from discovery ({issue['ref']}) [run {run_id}]", author)
    store.ledger(run_id=run_id, product_id=pid, order_id=order_id, stage="analyse", harness="harness.mold", model="-",
                 tokens_in=0, tokens_out=0, cost_usd=0.0, started_ms=None, ended_ms=None, outcome="committed",
                 commit_sha=sha, notes=f"mold v1 commit {issue['ref']}")

    # ---- plan: interface + issues ---------------------------------------------------------------
    set_state("building", "plan", "fixing the interface and issues")
    runtime_doc = (KIT / "RUNTIME.md").read_text()
    strict_plans = os.environ.get("HARNESS_STRICT_PLANS") == "1"
    interface = await make_plan(mold=mold, tools=tools, runtime_doc=runtime_doc, samples=samples, order=order,
                                product_id=pid, strict_plans=strict_plans)
    write_json(repo / "mold" / "interface.json", interface)
    impl_issue = await _issue(gh, repo_name, f"Implement v1.0.0 from mold v1 (run {run8})",
                              "\n\n".join(f"### {i.get('title')}\n{i.get('body')}" for i in interface.get("issues", []))
                              + f"\n\nSim Hours run: `{run_id}`")
    await commit_all(repo, f"Interface for v1.0.0 ({impl_issue['ref']}) [run {run_id}]", author)

    # ---- implement + examine in parallel, then gate ------------------------------------------------
    set_state("building", "implement", "builder agent writing the app; examiner writing holdout checks")
    checks_task = asyncio.create_task(write_checks(mold=mold, interface=interface, policies=policies,
                                                   checks_dir=settings.checks_dir, run_id=run_id, product_id=pid,
                                                   order_id=order_id, tag="v1"))
    feedback = ""
    verdict = None
    built = None
    deadline = time.time() + BUILD_BUDGET_S
    best = (-1, None, None)  # (passed, snapshot dir, verdict)
    rnd = 0
    while True:
        rnd += 1
        built = await build(repo=repo, mold=mold, interface=interface, runtime_doc=runtime_doc, tools=tools,
                            samples=samples, run_id=run_id, product_id=pid, order_id=order_id,
                            gate_feedback=feedback, evidence=evidence, deadline=deadline,
                            max_rounds=int(os.environ.get("HARNESS_BUILDER_ROUNDS", "2")))
        await checks_task
        set_state("testing", "gate", f"gate round {rnd}")
        verdict = await run_gate(repo=repo, checks_dir=settings.checks_dir, product_id=pid, version="1.0.0",
                                 run_id=run_id, evidence=evidence, strict_plans=strict_plans)
        store.ledger(run_id=run_id, product_id=pid, order_id=order_id, stage="evaluate", harness="gate (podman)",
                     model="-", tokens_in=0, tokens_out=0, cost_usd=0.0, started_ms=None, ended_ms=None,
                     outcome="pass" if verdict["pass"] else "fail",
                     notes=f"round {rnd}: {verdict['passed']}/{verdict['checks']} {json.dumps(verdict['failed_rules'])[:300]}")
        if _complete(repo) and not verdict.get("blocked") and verdict["passed"] > best[0]:
            best = (verdict["passed"], _snapshot(repo, run_dir(run_id) / f"best-{rnd}"), verdict)
        if verdict["pass"] and _complete(repo):
            break
        if time.time() > deadline - 240:
            if _complete(repo):
                log.warning("build budget spent after gate round %d; stopping repairs", rnd)
                break
            if time.time() > deadline + EXTRA_FOR_MISSING_S:
                raise RuntimeError("no complete build (app/decide.py or app/gather.py missing) after the extra time")
            log.warning("build budget spent but required files are missing; building on")
        elif rnd >= MAX_GATE_ROUNDS and _complete(repo):
            break
        feedback = feedback_for_builder(verdict)
    if not verdict["pass"] and best[1] is not None and best[2] is not verdict:
        _restore(best[1], repo)  # release the best candidate seen, not the last one
        verdict = best[2]
    if verdict.get("blocked"):
        raise RuntimeError(f"no releasable plan after {rnd} rounds: {verdict.get('error') or verdict['failed_rules']}")
    waived = not verdict["pass"]
    if waived and os.environ.get("HARNESS_GATE_WAIVER", "1") != "1":
        raise RuntimeError(f"gate failed after {MAX_GATE_ROUNDS} rounds: {verdict['failed_rules']}")
    note = (f"gate {verdict['passed']}/{verdict['checks']}" + (" WAIVED (released on best candidate; failures recorded)"
                                                              if waived else " pass"))
    write_json(repo / "release" / "1.0.0.json", {"version": "1.0.0", "gate": verdict, "waived": waived, "run_id": run_id})
    sha = await commit_all(repo, f"Release 1.0.0: app from mold v1 ({impl_issue['ref']}) [run {run_id}]\n\n{note}", author)
    if gh.enabled:
        for attempt in range(4):
            try:
                await gh.push(repo, repo_name)
                store.event("release.pushed", run_id, product_id=pid, version="1.0.0", commit_sha=sha)
                break
            except Exception as e:  # GitHub down must not stop the release; the commit is pushed again by the change
                store.event("release.push_failed", run_id, product_id=pid, version="1.0.0", attempt=attempt + 1,
                            error=str(e)[:300])
                await asyncio.sleep(3 * 2**attempt)
        try:
            await gh.comment(repo_name, impl_issue["number"], f"Released 1.0.0 at `{sha}`: {note}")
        except Exception as e:
            log.warning("issue comment failed: %s", e)

    # ---- deploy + release ----------------------------------------------------------------------------
    set_state("deploying", "deploy", "starting 1.0.0")
    supervisor.stage_release(repo, pid, "1.0.0")
    app = await supervisor.start_version(run_id=run_id, product_id=pid, version="1.0.0", world=world, commit_sha=sha)
    await supervisor.switch(pipe.traffic, run_id=run_id, product_id=pid, app=app, order_id=order_id)
    release = {"product_id": pid, "version": "1.0.0", "commit_sha": sha,
               "notes": f"Built by the harness from mold v1; {note}; issue {impl_issue['ref']}"}
    if repo_url:
        release["repo_url"] = repo_url
    res = await w.factory.call_retry("mark_build_complete", {"order_id": order_id, "release": release})
    store.event("release.marked", run_id, order_id=order_id, result=res)
    store.execute("UPDATE releases SET order_id=? WHERE run_id=? AND product_id=? AND version=?", (order_id, run_id, pid, "1.0.0"))
    store.ledger(run_id=run_id, product_id=pid, order_id=order_id, stage="release", harness="harness.deploy", model="-",
                 tokens_in=0, tokens_out=0, cost_usd=0.0, started_ms=None, ended_ms=None, outcome="live", commit_sha=sha,
                 notes=f"1.0.0 live; mark_build_complete seq {res.get('seq') if isinstance(res, dict) else res}")
    set_state("live", "released", note, release="1.0.0")


EXTRA_FOR_MISSING_S = float(os.environ.get("HARNESS_BUILD_EXTRA_S", "900"))


def _complete(repo) -> bool:
    return all((repo / f).exists() for f in ("app/decide.py", "app/gather.py"))


def _snapshot(repo, dst):
    import shutil
    if dst.exists():
        shutil.rmtree(dst)
    for sub in ("app", "tests"):
        if (repo / sub).exists():
            shutil.copytree(repo / sub, dst / sub)
    return dst


def _restore(src, repo) -> None:
    import shutil
    for sub in ("app", "tests"):
        if (src / sub).exists():
            if (repo / sub).exists():
                shutil.rmtree(repo / sub)
            shutil.copytree(src / sub, repo / sub)


async def _prepare_repo(repo, gh: GitHubApp, repo_name: str) -> None:
    if (repo / ".git").exists():
        return
    await init_repo(repo)
    if gh.enabled:
        # continue the client's repository history when it already exists
        tok = await gh.token()
        import subprocess
        url = f"https://x-access-token:{tok}@github.com/{gh.org}/{repo_name}.git"
        p = await asyncio.to_thread(subprocess.run, ["git", "pull", "-q", url, "main"], cwd=str(repo),
                                    capture_output=True, text=True)
        if p.returncode != 0:
            log.info("no existing history for %s (new repository)", repo_name)


async def _issue(gh: GitHubApp, repo_name: str, title: str, body: str) -> dict:
    if not gh.enabled:
        return {"number": 0, "url": None, "ref": "no-issue: GitHub App not configured"}
    i = await gh.create_issue(repo_name, title, body)
    i["ref"] = f"#{i['number']}"
    return i


def _write_readme(repo, mold: dict, order: dict) -> None:
    (repo / "README.md").write_text(
        f"# {order.get('client_name')}: {mold.get('product') or 'app'}\n\n{mold.get('summary', '')}\n\n"
        "Generated and released by the delivery harness. People decide the mold (`mold/`); agents write `app/`.\n\n"
        "- `mold/`: the mold (MOLD.md, mold.json), the interview it came from, the interface\n"
        "- `policy/policies.json`: policy versions as data (picked by when a ticket was opened)\n"
        "- `app/`: written by the builder agent\n- `runtime/`: the harness's product runtime (vendored)\n"
        "- `release/`: one record per release with its gate verdict\n")
