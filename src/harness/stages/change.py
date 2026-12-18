"""change order: mold diff -> (builder only if structural) -> gate -> new version beside the old ->
switch -> report_change_live.

The change becomes a new policy version in the mold with effective_from = the change order's
virtual time. The app picks the policy by when a ticket was opened, so tickets opened before
the change keep the old rules even when they are finished by the new version.
While this runs, the traffic channel holds tickets opened after the change (see traffic.router).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

from ..config import settings
from ..deploy import supervisor
from ..discovery.mold import mold_markdown, policies_from_mold
from ..build.builder import build, patch_decide
from ..kit.runtime.llm import THINKING
from ..gate.examiner import write_checks
from ..gate.gate import feedback_for_builder, run_gate
from ..github_app.app import GitHubApp, commit_all, repo_name_for
from ..stages.router import call_stage
from ..store import now_ms, store
from ..world.client import run_dir
from .common import KIT, product_repo, service_tools, write_json

log = logging.getLogger("change")

SYSTEM = """You turn a client's change order into a precise diff of a MOLD (the spec an app is built from).
Given the current mold (rules, params with values, decisions) and the change text, reply with JSON:
{"summary": "one line", "param_changes": {"existing_param": new_value}, "new_params": {"name": {"value": ..., "unit": "...",
 "meaning": "..."}}, "rule_changes": [{"id": "R?", "text": "new rule text with {param} placeholders"}],
 "structural": true|false, "why_structural": "...", "assumptions": ["... defaults you chose, with reasons ..."]}
Use existing param names whenever the change is about an existing number. A change is structural only if the app needs
NEW logic (a new kind of condition or calculation) that existing params cannot express. Keep values in the mold's units
(minor units for money, days, percent as a number like 10)."""


async def run_change(pipe, order: dict, world: dict) -> None:
    t0 = time.time()
    run_id, order_id, pid = order["run_id"], order["order_id"], order["product_id"]
    set_state = lambda *a, **k: pipe.orders.set_state(run_id, order_id, *a, **k)  # noqa: E731
    w = pipe.world(run_id)
    repo = product_repo(pid)
    evidence = run_dir(run_id) / "sandbox-commands.txt"
    set_state("building", "change", "reading the change order")
    mold = json.loads((repo / "mold" / "mold.json").read_text())
    interface = json.loads((repo / "mold" / "interface.json").read_text())
    old_policies = json.loads((repo / "policy" / "policies.json").read_text())
    live = pipe.traffic.product(run_id, pid).live
    cur_version = live.version if live else "1.0.0"
    major, minor, _ = (int(x) for x in cur_version.split("."))
    new_version = f"{major}.{minor + 1}.0"

    sc = await call_stage("change", SYSTEM, json.dumps({"MOLD": {k: mold.get(k) for k in ("rules", "params", "decisions")},
                                                       "CHANGE": order.get("request_text"),
                                                       "virtual_now": order.get("virtual_now")}, indent=1),
                          run_id=run_id, product_id=pid, order_id=order_id, max_tokens=6000, note="change diff")
    diff = sc.result.data if isinstance(sc.result.data, dict) else {}

    # ---- new mold version ---------------------------------------------------------------------
    params = dict(mold.get("params") or {})
    for k, v in (diff.get("new_params") or {}).items():
        params.setdefault(k, {"value": None, "unit": (v or {}).get("unit"), "meaning": (v or {}).get("meaning"),
                              "sources": [], "default": True, "reason": "neutral before the change order"})
    mold["params"] = params
    base_vals = old_policies[-1]["params"]
    new_vals = dict(base_vals)
    for k, v in (diff.get("param_changes") or {}).items():
        new_vals[k] = v
    for k, v in (diff.get("new_params") or {}).items():
        new_vals[k] = (v or {}).get("value")
        # earlier policy versions get the neutral value for a new param
        for p in old_policies:
            p["params"].setdefault(k, _neutral((v or {}).get("value")))
    pv = str(len(old_policies) + 1)
    versions = [{"version": p["version"], "effective_from": p["effective_from"], "params": p["params"], "note": p.get("note", "")}
                for p in old_policies]
    versions.append({"version": pv, "effective_from": order.get("virtual_now"), "params": new_vals,
                     "note": f"change order {order_id}: {diff.get('summary', '')}"})
    mold["policy_versions"] = versions
    mold["mold_version"] = int(mold.get("mold_version") or 1) + 1
    for rc in diff.get("rule_changes") or []:
        for r in mold.get("rules", []):
            if r.get("id") == rc.get("id"):
                r.setdefault("history", []).append({"text": r.get("text"), "until_policy": pv})
                r["text"] = rc.get("text") or r["text"]
    mold.setdefault("decisions", []).append({
        "id": f"D-change-{pv}", "topic": "change order", "decision": diff.get("summary", ""),
        "sources": [f"change order {order_id}"], "default": False,
        "reason": "Tickets opened from the change order's virtual time follow policy v" + pv + "; earlier ones keep theirs."})
    for a in diff.get("assumptions") or []:
        mold["decisions"].append({"id": f"D-change-{pv}-default", "topic": "change order gap", "decision": a,
                                  "sources": [], "default": True, "reason": "not stated in the change order"})
    policies = [{"version": v["version"], "effective_from": v["effective_from"], "params": v["params"], "note": v["note"]}
                for v in versions]
    write_json(repo / "mold" / "mold.json", mold)
    write_json(repo / "policy" / "policies.json", policies)
    conv = json.loads((repo / "mold" / "conversation.json").read_text()) if (repo / "mold" / "conversation.json").exists() else []
    (repo / "mold" / "MOLD.md").write_text(mold_markdown(mold, conv))

    gh = GitHubApp()
    repo_name = repo_name_for(order.get("client_name") or pid, mold.get("product"))
    if gh.enabled:
        try:
            await gh.token()  # loads the App's bot identity: without it the commit author falls back to a generic name
        except Exception as e:
            log.warning("GitHub App token failed: %s", e)
    author = gh.author if gh.enabled else ("delivery-harness[bot]", "delivery-harness@users.noreply.github.com")
    issue = {"ref": "no-issue: GitHub App not configured", "number": 0}
    if gh.enabled:
        issue = await gh.create_issue(repo_name, f"Change {order_id}: {diff.get('summary', '')[:120]} (run {run_id[:8]})",
                                      f"Change order text:\n\n> {order.get('request_text')}\n\nDiff:\n```json\n"
                                      f"{json.dumps(diff, indent=1)}\n```\n\nSim Hours run: `{run_id}`")
        issue["ref"] = f"#{issue['number']}"

    # ---- data-only or structural ---------------------------------------------------------------
    decide_src = (repo / "app" / "decide.py").read_text() if (repo / "app" / "decide.py").exists() else ""
    touched = list((diff.get("param_changes") or {}).keys()) + list((diff.get("new_params") or {}).keys())
    unsupported = [k for k in touched if k not in decide_src]
    structural = bool(diff.get("structural")) or bool(unsupported)
    set_state("building", "change-build" if structural else "change-data",
              f"{'structural' if structural else 'data-only'} change -> {new_version}")
    if structural:
        runtime_doc = (KIT / "RUNTIME.md").read_text()
        tools = service_tools(json.loads((repo / "world" / "tools.json").read_text()))
        samples = json.loads((repo / "world" / "samples.json").read_text())
        fb = (f"CHANGE ORDER: {order.get('request_text')}\nNew policy version {pv} applies to tickets opened at or after "
              f"{order.get('virtual_now')}; earlier tickets keep earlier policy versions (ctx.policy_at by opened time). "
              f"Params decide() must now read: {touched}. Keep all existing behaviour for earlier policy versions.")
        THINKING.set("low")  # the change is latency-critical: held deliveries wait for it
        patched = await patch_decide(repo=repo, change_text=str(order.get("request_text") or ""), policies=policies,
                                     interface=interface, touched=touched, run_id=run_id, product_id=pid,
                                     order_id=order_id)
        if not patched:
          await build(repo=repo, mold=mold, interface=interface, runtime_doc=runtime_doc, tools=tools, samples=samples,
                      run_id=run_id, product_id=pid, order_id=order_id, gate_feedback=fb, evidence=evidence,
                      max_rounds=2, only=["app/decide.py"], tests_blocking=False)

    # ---- gate: regression checks now; checks for the new policy follow -----------------------------
    set_state("testing", "change-gate", "regression gate")
    verdict = await run_gate(repo=repo, checks_dir=settings.checks_dir, product_id=pid, version=new_version,
                             run_id=run_id, evidence=evidence)
    store.ledger(run_id=run_id, product_id=pid, order_id=order_id, stage="evaluate", harness="gate (podman)", model="-",
                 tokens_in=0, tokens_out=0, cost_usd=0.0, started_ms=None, ended_ms=None,
                 outcome="pass" if verdict["pass"] else "fail",
                 notes=f"change regression: {verdict['passed']}/{verdict['checks']}")
    if structural and decide_src:
        verdict, rejected = await _guard_patch(repo, decide_src, verdict, pid=pid, pv=pv, run_id=run_id,
                                               cur_version=cur_version, new_version=new_version, evidence=evidence)
        if rejected:
            structural = False
            diff["summary"] = f"{diff.get('summary', '')} (code patch rejected: {rejected}; params-only release)".strip()
            store.event("change.patch_rejected", run_id, order_id=order_id, reason=rejected)
    write_json(repo / "release" / f"{new_version}.json", {"version": new_version, "gate": verdict, "run_id": run_id,
                                                         "change_order": order_id, "structural": structural})
    sha = await commit_all(repo, f"Release {new_version}: policy v{pv} from change {order_id} ({issue['ref']}) "
                                 f"[run {run_id}]\n\n{diff.get('summary', '')}", author)

    # ---- blue-green: new version beside the old, then switch -----------------------------------------
    set_state("deploying", "change-deploy", f"starting {new_version} beside {cur_version}")
    supervisor.stage_release(repo, pid, new_version)
    app = await supervisor.start_version(run_id=run_id, product_id=pid, version=new_version,
                                         world=pipe.world(run_id).world, commit_sha=sha)
    await supervisor.switch(pipe.traffic, run_id=run_id, product_id=pid, app=app, order_id=order_id)
    pipe.traffic.end_change(run_id, pid, order_id)
    res = await w.factory.call_retry("report_change_live", {"order_id": order_id, "version": new_version, "commit_sha": sha})
    store.event("release.change_live", run_id, order_id=order_id, result=res, seconds=round(time.time() - t0, 1))
    store.ledger(run_id=run_id, product_id=pid, order_id=order_id, stage="change", harness="harness.change", model="-",
                 tokens_in=0, tokens_out=0, cost_usd=0.0, started_ms=int(t0 * 1000), ended_ms=now_ms(), outcome="live",
                 commit_sha=sha, notes=f"{new_version} live in {time.time() - t0:.1f}s ({'structural' if structural else 'data-only'})")
    set_state("live", "released", f"{new_version} live ({'structural' if structural else 'data-only'} change)",
              release=new_version)
    # after the switch: push, comment, and examine the new policy (recorded; failures become issues)
    asyncio.create_task(_after(gh, repo, repo_name, issue, sha, mold, interface, policies, run_id, pid, order_id,
                               new_version, evidence))


async def _guard_patch(repo, decide_src, verdict, *, pid, pv, run_id, cur_version, new_version, evidence):
    """A changed decide.py goes live only if it does not crash, under the old checks or under the new policy
    version, and passes at least as many regression checks as the live version. Otherwise the previous
    decide.py is restored: the new policy params still apply wherever decide() already reads them."""
    reasons = []
    if verdict.get("error"):
        reasons.append(f"gate error {verdict['error']}")
    try:
        old = json.loads((repo / "release" / f"{cur_version}.json").read_text()).get("gate") or {}
    except (OSError, ValueError):
        old = {}
    if verdict.get("crashed", 0) > old.get("crashed", 0):
        reasons.append(f"new crashes on regression checks: {(verdict.get('crashes') or ['?'])[0]}")
    if old.get("passed") is not None and verdict.get("passed", 0) < old["passed"]:
        reasons.append(f"regression {verdict.get('passed')}/{verdict.get('checks')} < {old['passed']}")
    # smoke: every check's inputs under the NEW policy version; only crashes count (expectations are old)
    try:
        checks = json.loads((settings.checks_dir / pid / "checks.json").read_text())
        for c in checks.get("checks") or []:
            c["policy_version"] = pv
            c.pop("param_overrides", None)
        sdir = settings.var_dir / "smoke" / run_id[:8]
        write_json(sdir / pid / "checks.json", checks)
        sm = await run_gate(repo=repo, checks_dir=sdir, product_id=pid, version=f"{new_version}-smoke",
                            run_id=run_id, evidence=evidence)
        if sm.get("error"):
            reasons.append(f"smoke error {sm['error']}")
        elif sm.get("crashes"):
            reasons.append(f"crashes under policy v{pv}: {sm['crashes'][0]}")
    except Exception as e:  # the guard must never block a change; log and fall back to the regression verdict
        log.warning("change smoke failed to run: %s", e)
    if not reasons:
        return verdict, None
    log.warning("change: patched decide.py rejected (%s); restoring the previous decide.py", "; ".join(reasons))
    (repo / "app" / "decide.py").write_text(decide_src)
    verdict = await run_gate(repo=repo, checks_dir=settings.checks_dir, product_id=pid, version=new_version,
                             run_id=run_id, evidence=evidence)
    return verdict, "; ".join(reasons)[:300]


async def _after(gh, repo, repo_name, issue, sha, mold, interface, policies, run_id, pid, order_id, version, evidence):
    if gh.enabled:
        # the release commit must reach the product repository: retry, and record the outcome
        for attempt in range(6):
            try:
                await gh.push(repo, repo_name)
                store.event("release.pushed", run_id, product_id=pid, version=version, commit_sha=sha)
                break
            except Exception as e:
                store.event("release.push_failed", run_id, product_id=pid, version=version, attempt=attempt + 1,
                            error=str(e)[:300])
                await asyncio.sleep(5 * 2**attempt)
    try:
        if gh.enabled:
            await gh.comment(repo_name, issue["number"], f"Released {version} at `{sha}`.")
        await write_checks(mold=mold, interface=interface, policies=policies, checks_dir=settings.checks_dir,
                           run_id=run_id, product_id=pid, order_id=order_id, tag=f"v{version}")
        verdict = await run_gate(repo=repo, checks_dir=settings.checks_dir, product_id=pid, version=version,
                                 run_id=run_id, evidence=evidence)
        store.ledger(run_id=run_id, product_id=pid, order_id=order_id, stage="evaluate", harness="gate (podman)", model="-",
                     tokens_in=0, tokens_out=0, cost_usd=0.0, started_ms=None, ended_ms=None,
                     outcome="pass" if verdict["pass"] else "fail",
                     notes=f"post-change full gate {version}: {verdict['passed']}/{verdict['checks']} "
                           f"{json.dumps(verdict['failed_rules'])[:300]}")
        if gh.enabled and not verdict["pass"]:
            await gh.create_issue(repo_name, f"Gate after {version}: {verdict['checks'] - verdict['passed']} checks fail",
                                  feedback_for_builder(verdict) + f"\n\nSim Hours run: `{run_id}`")
    except Exception as e:
        log.warning("post-change work failed: %s", e)


def _neutral(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return 0
    if isinstance(v, list):
        return []
    if isinstance(v, dict):
        return {}
    return None
