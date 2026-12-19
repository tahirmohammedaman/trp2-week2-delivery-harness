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
(must not change the outcome); low reading confidence; each SCHEDULED job in the mold's deliveries (facts with
delivery_kind "schedule.<job>", reading {"no_customer_text": true, "confidence": 1.0}: the report's action types, never a
hand-off); and, when the mold has more than one policy version, the same cases under each version. Give each check a "calc" field: one line with the numbers used (e.g. "2 x 1250 = 2500"). 30-45 checks.
Reply as JSON: {"checks": [...]}"""


def _covered(checks: list[dict]) -> set:
    return {r for c in checks for r in (c.get("rules") or []) if isinstance(r, str)}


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
    sched = [d for d in (mold.get("deliveries") or []) if isinstance(d, dict) and str(d.get("kind", "")).startswith("schedule.")]
    if sched:
        base["deliveries"] = mold.get("deliveries")
        jobs.append(("scheduled-jobs", [], []))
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
        elif name == "scheduled-jobs":
            focus["task"] = ("Write 2-4 checks for each scheduled job in MOLD.deliveries (kind schedule.*): facts with that "
                             "delivery_kind and the records it reports on, reading {\"no_customer_text\": true, "
                             "\"confidence\": 1.0}; expect the report's action types and no hand-off.")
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
                c["_model"] = sc.result.model
                c["authority"] = "example" if name == "examples" else "examiner"
                all_checks.append(c)

    await asyncio.gather(*(one(*j) for j in jobs))
    # coverage: every rule must have a check; one more round for the rules no check names yet
    rule_ids = [r.get("id") for r in rules if isinstance(r, dict) and r.get("id")]
    missing = [r for r in rules if r.get("id") in set(rule_ids) - _covered(all_checks)]
    if missing:
        log.info("examiner: rules with no check yet %s; one more round", [r.get("id") for r in missing])
        await asyncio.gather(*(one(",".join(r.get("id", "?") for r in g), g, []) for g in _groups(missing)))
    for i, c in enumerate(all_checks):
        c["id"] = f"C{i + 1:03d}"
    valid, dropped = _validate(all_checks, interface.get("facts_schema") or {})
    verified, disputed, audit_models = await _audit(valid, base, rules, examples, policies, iface,
                                                    run_id=run_id, product_id=product_id, order_id=order_id, tag=tag)
    min_verified = 10
    if len(verified) >= min_verified:
        valid = verified
    else:
        log.warning("examiner: only %d checks verified; keeping all %d (disputes recorded)", len(verified), len(valid))
    covered = _covered(valid)
    coverage = {"rules": rule_ids, "covered": [r for r in rule_ids if r in covered],
                "uncovered": [r for r in rule_ids if r not in covered]}
    out = {"product_id": product_id, "run_id": run_id, "tag": tag, "coverage": coverage, "examiner_models": sorted(models_used),
           "auditor_models": sorted(audit_models), "builder_family_avoided": avoid, "checks": valid,
           "verified": len(verified), "disputed": len(disputed), "dropped": dropped, "errors": errors}
    d = checks_dir / product_id
    d.mkdir(parents=True, exist_ok=True)
    (d / f"checks-disputed-{tag}.json").write_text(json.dumps(disputed, indent=1))
    (d / f"checks-{tag}.json").write_text(json.dumps(out, indent=1))
    if valid:  # a failed examiner round never replaces the checks the gate already runs
        (d / "checks.json").write_text(json.dumps(out, indent=1))
    log.info("examiner: %d checks in the gate (%d verified, %d disputed, %d dropped, %d errors)",
             len(valid), len(verified), len(disputed), len(dropped), len(errors))
    if not valid:
        raise RuntimeError(f"examiner wrote no usable checks: {errors[:3]}")
    return out


AUDIT_SYSTEM = """You are an independent AUDITOR. For each CASE apply the client's rules (MOLD, POLICIES) to its facts
and reading and compute the result yourself. Apply EVERY rule that touches the result (fees, deductions, caps, rounding
half up to integer minor units, approval limits, hand-offs to a person, identification). Use the enum values of the
INTERFACE plan_schema. Put a one-line "calc" with the numbers used (e.g. "2 x 1250 = 2500") first in each result.
Reply as compact JSON: {"results": [{"id": "...", "calc": "...", "outcome": "...", "status": "...",
 "approval_required": true|false, "approval_amount": int, "money": {"<action type>": total minor units}}]}"""


async def _audit(checks: list[dict], base: dict, rules: list, examples: list, policies: list[dict], iface: dict, *,
                 run_id: str, product_id: str, order_id: str, tag: str, batch: int = 8):
    """Second opinion on every check, computed blind (the auditor never sees `expect`).
    A check is kept for the gate only when both agree on every field the examiner asserted."""
    from ..stages.router import family
    mold = dict(base, rules=rules, examples=examples)
    pols = [{"version": p["version"], "effective_from": p["effective_from"], "params": p["params"]} for p in policies]
    verified, disputed, models = [], [], set()
    sem = asyncio.Semaphore(2)

    async def one(group):
        cases = [{"id": c["id"], "policy_version": c.get("policy_version", "1"), "facts": c["facts"],
                  "reading": c.get("reading") or {}} for c in group]
        user = json.dumps({"MOLD": mold, "POLICIES": pols, "INTERFACE": {"plan_schema": iface.get("plan_schema")},
                           "CASES": cases}, separators=(",", ":"))
        writer = {c.get("_model", "") for c in group}
        avoid = family(next(iter(writer))) if len(writer) == 1 and next(iter(writer)) else None
        async with sem:
            try:
                sc = await call_stage("audit", AUDIT_SYSTEM, user, run_id=run_id, product_id=product_id,
                                      order_id=order_id, max_tokens=6000, temperature=0.0,
                                      note=f"audit {tag} {group[0]['id']}..{group[-1]['id']}", avoid_family=avoid)
            except Exception as e:
                for c in group:
                    disputed.append(dict(c, dispute={"audit_error": str(e)[:200]}))
                return
        models.add(f"{sc.result.provider}/{sc.result.model}")
        data = sc.result.data if isinstance(sc.result.data, dict) else {}
        got = {str(r.get("id")): r for r in data.get("results", []) if isinstance(r, dict)}
        for c in group:
            diff = _disagreement(c.get("expect") or {}, got.get(c["id"]))
            c["audit"] = {"model": f"{sc.result.provider}/{sc.result.model}", "agree": not diff}
            (disputed if diff else verified).append(dict(c, dispute=diff) if diff else c)

    await asyncio.gather(*(one(checks[i:i + batch]) for i in range(0, len(checks), batch)))
    order = {c["id"]: i for i, c in enumerate(checks)}
    verified.sort(key=lambda c: order.get(c["id"], 0))
    return verified, disputed, models


def _norm(t) -> str:
    t = str(t or "").strip().lower()
    for pre in ("payments_", "payment_", "helpdesk_", "teamchat_", "chat_", "policy_"):
        if t.startswith(pre):
            return t[len(pre):]
    return t


def _disagreement(expect: dict, got: dict | None) -> dict:
    if not got:
        return {"missing": "auditor gave no result"}
    for k in ("result", "plan", "expected", "expect"):
        if isinstance(got.get(k), dict):
            got = {**got, **got[k]}
    diff = {}
    for k in ("outcome", "status", "approval_required"):
        if k in expect and expect[k] != got.get(k):
            diff[k] = [expect[k], got.get(k)]
    if expect.get("approval_required") and "approval_amount" in expect and expect["approval_amount"] != got.get("approval_amount"):
        diff["approval_amount"] = [expect["approval_amount"], got.get("approval_amount")]
    em, gm = {}, {}
    for t, v in (expect.get("money") or {}).items():
        em[_norm(t)] = v
    for t, v in (got.get("money") or {}).items() if isinstance(got.get("money"), dict) else []:
        gm[_norm(t)] = v
    for t, v in em.items():
        if v != gm.get(t, 0 if not v else None):
            diff[f"money.{t}"] = [v, gm.get(t)]
    return diff


def _groups(rules: list[dict], size: int = 2) -> list[list[dict]]:
    return [rules[i:i + size] for i in range(0, len(rules), size)]


SYSTEM_SHORT = """You are the EXAMINER of a software factory. From the client's MOLD and the app's INTERFACE you write holdout
checks for the FOCUS rules: concrete inputs and the expected result, computed by YOU from the rules (no code exists for you).
Each check: {"rules": ["R1"], "title": "...", "policy_version": "1",
 "calc": "<one line with the numbers used, e.g. paid 18000 - label 800 = 17200; 17200 <= 25000 so no approval>",
 "facts": {EVERY facts_schema required field, realistic, dates ISO, amounts integer minor units},
 "reading": {reading_schema fields; confidence 0.9},
 "expect": {only keys you are sure of: "outcome", "status", "approval_required", "approval_amount",
            "money": {"<action type>": total minor units}, "action_types_include": [], "action_types_exclude": []}}
In EVERY check apply ALL rules that touch the result, not only the focus rule: fees, deductions, caps, rounding, approval
limits and hand-offs (e.g. a refund check must still deduct a label fee if the mold says so). Write "calc" BEFORE "expect"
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


# shared reading of policy wording (see harness/principles.py)
from ..principles import DECISION_PRINCIPLES as _DP  # noqa: E402
SYSTEM = SYSTEM + _DP
SYSTEM_SHORT = SYSTEM_SHORT + _DP
AUDIT_SYSTEM = AUDIT_SYSTEM + _DP
