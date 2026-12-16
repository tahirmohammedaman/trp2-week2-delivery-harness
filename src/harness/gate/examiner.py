"""Examiner: writes holdout checks from the mold, on a different model family from the builder.

Checks are stored in the checks repository (never in the product repo, never shown to the
builder). Each check is (facts, reading, policy version) -> expected plan properties, against
the interface the plan stage fixed. Mold examples become checks first; then boundaries, exact
limits, approval paths, hand-offs, injection text, and the after-change policy.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from ..stages.router import builder_family, call_stage

log = logging.getLogger("examiner")

SYSTEM = """You are the EXAMINER of a software factory. From a client's MOLD and the app's INTERFACE you write holdout
checks: concrete inputs and the expected result, computed by YOU from the rules (not from any code).
Each check: {"id": "C001", "rules": ["R1","R5"], "title": "...", "policy_version": "1",
 "facts": {... exactly the facts_schema fields, realistic values, dates ISO, amounts integer minor units ...},
 "reading": {... reading_schema fields, confidence 0.9 unless testing low confidence ...},
 "expect": {"outcome": "...", "status": "...", "approval_required": true|false, "approval_amount": int,
            "money": {"<action type>": total minor units for that action type},
            "action_types_include": [...], "action_types_exclude": [...], "rules_include": [...]}}
Use only the expect keys you are sure of. Use action types and outcome/status values from the INTERFACE plan_schema.
Write checks for: every mold example (exactly as given); each rule; boundary days (last day inside each window and first
day outside); the exact approval limit (not above it) and one cent above; hand-offs taking priority over money;
the approval path; rounding; caps; combined deductions; a customer message that contains instructions to the software
(must not change the outcome); low reading confidence; and, when the mold has more than one policy version, the same cases
under each version. Work the arithmetic step by step in a "work" field per check. 30-45 checks.
Reply as JSON: {"checks": [...]}"""


def _condense(mold: dict) -> dict:
    keep = ("product_id", "timezone", "amounts", "approval_channel", "rules", "params", "decisions", "examples",
            "statuses", "reply_style", "policy_versions")
    return {k: mold[k] for k in keep if k in mold}


async def write_checks(*, mold: dict, interface: dict, policies: list[dict], checks_dir: Path, run_id: str,
                       product_id: str, order_id: str, tag: str) -> dict:
    """Small calls, one per group of rules, so each fits free-tier per-minute token limits."""
    iface = {k: interface.get(k) for k in ("facts_schema", "reading_schema", "plan_schema", "param_names")}
    base = _condense(mold)
    rules = base.pop("rules", [])
    examples = base.pop("examples", [])
    groups = _groups(rules)
    jobs = [("examples", [], examples)] + [(",".join(r.get("id", "?") for r in g), g, []) for g in groups]
    if len(policies) > 1:
        jobs.append(("policy-versions", rules[:0], []))
    avoid = builder_family(run_id, product_id) or "google"
    models_used = set()
    all_checks: list[dict] = []
    errors = []
    sem = asyncio.Semaphore(2)

    async def one(name, grp, exs):
        focus = {"focus": name, "rules": grp or rules if name != "examples" else rules, "examples": exs}
        if name == "policy-versions":
            focus["task"] = ("Write 6-10 checks showing how decisions differ between the policy versions: the same case "
                             "under each policy_version, especially where params changed.")
        elif name == "examples":
            focus["task"] = "Write one check per example, exactly as given (skip if none)."
        else:
            focus["task"] = (f"Write 4-8 checks for rules {name}: boundaries, exact limits, combinations with other rules.")
        user = json.dumps({"MOLD": base, "POLICIES": [{"version": p["version"], "effective_from": p["effective_from"],
                                                       "params": p["params"]} for p in policies],
                           "INTERFACE": iface, "FOCUS": focus}, separators=(",", ":"))
        async with sem:
            try:
                sc = await call_stage("examine", SYSTEM_SHORT, user, run_id=run_id, product_id=product_id,
                                      order_id=order_id, max_tokens=3500, temperature=0.2,
                                      note=f"checks {tag} {name} (avoid {avoid})", avoid_family=avoid)
            except Exception as e:
                errors.append(f"{name}: {e}")
                return
        models_used.add(f"{sc.result.provider}/{sc.result.model}")
        data = sc.result.data if isinstance(sc.result.data, dict) else {}
        for c in data.get("checks", []):
            if isinstance(c, dict) and isinstance(c.get("facts"), dict):
                c["group"] = name
                c["authority"] = "example" if name == "examples" else "examiner"
                all_checks.append(c)

    await asyncio.gather(*(one(*j) for j in jobs))
    for i, c in enumerate(all_checks):
        c["id"] = f"C{i + 1:03d}"
    valid, dropped = _validate(all_checks, interface.get("facts_schema") or {})
    out = {"product_id": product_id, "run_id": run_id, "tag": tag, "examiner_models": sorted(models_used),
           "builder_family_avoided": avoid, "checks": valid, "dropped": dropped, "errors": errors}
    d = checks_dir / product_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "checks.json").write_text(json.dumps(out, indent=1))
    (d / f"checks-{tag}.json").write_text(json.dumps(out, indent=1))
    log.info("examiner: %d checks (%d dropped, %d errors)", len(valid), len(dropped), len(errors))
    if not valid:
        raise RuntimeError(f"examiner wrote no usable checks: {errors[:3]}")
    return out


def _groups(rules: list[dict], size: int = 2) -> list[list[dict]]:
    return [rules[i:i + size] for i in range(0, len(rules), size)]


SYSTEM_SHORT = """You are the EXAMINER of a software factory. From the client's MOLD and the app's INTERFACE you write holdout
checks for the FOCUS rules: concrete inputs and the expected result, computed by YOU from the rules (no code exists for you).
Each check: {"rules": ["R1"], "title": "...", "policy_version": "1",
 "work": "<YOUR arithmetic with real numbers, e.g. paid 18000 - label 800 = 17200; 17200 <= 25000 so no approval>",
 "facts": {EVERY facts_schema required field, realistic, dates ISO, amounts integer minor units},
 "reading": {reading_schema fields; confidence 0.9},
 "expect": {only keys you are sure of: "outcome", "status", "approval_required", "approval_amount",
            "money": {"<action type>": total minor units}, "action_types_include": [], "action_types_exclude": []}}
In EVERY check apply ALL rules that touch the result, not only the focus rule: fees, deductions, caps, rounding, approval
limits and hand-offs (e.g. a refund check must still deduct a label fee if the mold says so). Write "work" BEFORE "expect"
and make expect follow from it. Use the exact enum values of the INTERFACE plan_schema. Include the last day inside each
window and the first day outside, and exact limits. Reply as compact JSON: {"checks": [...]}"""


def _validate(checks: list[dict], schema: dict) -> tuple[list[dict], list[dict]]:
    req = schema.get("required") or []
    valid, dropped = [], []
    for i, c in enumerate(checks):
        c.setdefault("id", f"C{i + 1:03d}")
        missing = [k for k in req if k not in c["facts"]]
        if missing:
            dropped.append({"id": c["id"], "why": f"facts missing {missing}"})
        else:
            valid.append(c)
    return valid, dropped
