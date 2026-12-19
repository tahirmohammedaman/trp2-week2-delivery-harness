"""Gate: runs the holdout checks against a candidate in a sandbox and returns a verdict.

The verdict given back to the builder holds rule ids and failure categories only, never a
check's inputs or expected values. Money-moving checks run twice (determinism). The full
record (which check failed) is written to the checks repository only.
"""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from pathlib import Path

from ..build.sandbox import run_container

RUNNER = Path(__file__).with_name("runner_in_container.py")


async def run_gate(*, repo: Path, checks_dir: Path, product_id: str, version: str, run_id: str, evidence: Path,
                   strict_plans: bool = False) -> dict:
    cdir = checks_dir / product_id
    cmd = ["python", "/gate/runner_in_container.py"]
    if strict_plans:
        cmd.append("--strict-plans")
    code, out, line = await run_container(
        [(repo, "/work", "ro"), (cdir, "/checks", "ro"), (RUNNER.parent, "/gate", "ro")],
        cmd, evidence=evidence, timeout_s=180)
    try:
        data = json.loads(out.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        data = {"error": "runner_output", "detail": out[-1500:]}
    results = data.get("results") or []
    by_rule: dict[str, list[str]] = defaultdict(list)
    for r in results:
        if not r["pass"]:
            for rule in r["rules"] or ["?"]:
                by_rule[rule].append(r["category"])
    n = len(results)
    passed = sum(1 for r in results if r["pass"])
    try:
        authority = {c.get("id"): c.get("authority", "examiner") for c in json.loads((cdir / "checks.json").read_text())["checks"]}
    except (OSError, ValueError, KeyError):
        authority = {}
    ex = [r for r in results if authority.get(r["id"]) == "example"]
    ex_pass = all(r["pass"] for r in ex)
    min_rate = float(os.environ.get("HARNESS_GATE_MIN_RATE", "0.85"))
    verdict = {
        "version": version, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "checks": n, "passed": passed, "rate": (passed / n) if n else 0.0,
        "money_checks_run_twice": sum(1 for r in results if r.get("money")),
        "failed_rules": {k: sorted(set(v)) for k, v in by_rule.items()},
        "crashes": sorted({r["crash"] for r in results if r.get("crash")})[:5],
        "crashed": sum(1 for r in results if r.get("crash")),
        "error": data.get("error"),
        "example_checks": len(ex), "example_checks_passed": sum(1 for r in ex if r["pass"]),
        "min_rate": min_rate,
        # people's worked examples are authoritative; examiner-derived checks can themselves be wrong
        "pass": bool(n) and ex_pass and (passed / n) >= min_rate and not data.get("error"),
    }
    if strict_plans:
        broken = sum(r["category"] in {"plan_not_object", "missing_outcome", "no_executable_action"}
                     or bool(r.get("crash")) for r in results)
        verdict["broken_plans"] = broken
        verdict["blocked"] = bool(code or data.get("error") or not n or broken * 2 > n)
        if verdict["blocked"]:
            verdict["pass"] = False
    rec = cdir / "gate-records"
    rec.mkdir(parents=True, exist_ok=True)
    (rec / f"{run_id[:8]}-{version}-{int(time.time())}.json").write_text(
        json.dumps({"verdict": verdict, "results": results, "detail": data.get("detail"), "container": line}, indent=1))
    return verdict


def feedback_for_builder(verdict: dict) -> str:
    """Only rule ids and categories: the builder must fix behaviour, not fit check data."""
    if verdict.get("error"):
        return f"Gate could not run your code: {verdict['error']} (does app/decide.py import with the standard library only?)"
    lines = [f"Gate: {verdict['passed']} of {verdict['checks']} holdout checks pass. Failing rules and how they fail:"]
    if verdict.get("broken_plans"):
        lines.append('Return a dict with a nonempty outcome and flat actions with "type" from action_tools. '
                     'The runtime skips nested tool/args calls. Keep intentional no-ops actionless.')
    for rule, cats in sorted(verdict["failed_rules"].items()):
        lines.append(f"- {rule}: {', '.join(cats)}")
    if verdict.get("crashes"):
        lines.append("Your decide() raised (fix these first):")
        lines += [f"- {c}" for c in verdict["crashes"]]
    lines.append("Re-read those rules, params and decisions in the mold and fix decide()/gather(); do not special-case inputs.")
    return "\n".join(lines)
