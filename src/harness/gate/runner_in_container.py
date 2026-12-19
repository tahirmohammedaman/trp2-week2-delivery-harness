"""Runs inside the gate container: /work = product repo (ro), /checks = checks dir (ro).
Prints one JSON object: {"results": [{"id", "rules", "pass", "category", "money"}]}.
Standard library only."""

import importlib
import json
import sys
import traceback

sys.path.insert(0, "/work")


def totals(plan):
    t = {}
    for a in plan.get("actions") or []:
        if isinstance(a, dict) and isinstance(a.get("amount"), int):
            t[a.get("type")] = t.get(a.get("type"), 0) + a["amount"]
    return t


def norm(t) -> str:
    """Action type names compare without service prefix or case: payments_refund == refund."""
    t = str(t or "").strip().lower()
    for pre in ("payments_", "payment_", "helpdesk_", "teamchat_", "chat_", "policy_"):
        if t.startswith(pre):
            return t[len(pre):]
    return t


def mapped_types(interface):
    """glue._spec accepts the action name or its tool name, with service prefixes optional."""
    return {norm(alias) for name, spec in (interface.get("action_tools") or {}).items()
            if isinstance(spec, dict) and spec.get("tool") for alias in (name, spec["tool"])}


def check_one(decide, policies, c, action_types=None):
    pv = str(c.get("policy_version") or "1")
    policy = next((p for p in policies if str(p.get("version")) == pv), policies[0])
    if c.get("param_overrides"):
        policy = {**policy, "params": {**policy["params"], **c["param_overrides"]}}
    exp = c.get("expect") or {}
    money = bool(exp.get("money") or exp.get("approval_amount"))
    runs = 2 if money else 1
    plans = []
    for _ in range(runs):
        plans.append(decide(json.loads(json.dumps(c["facts"])), json.loads(json.dumps(c.get("reading") or {})),
                            json.loads(json.dumps(policy))))
    if runs == 2 and json.dumps(plans[0], sort_keys=True, default=str) != json.dumps(plans[1], sort_keys=True, default=str):
        return False, "nondeterministic", money
    plan = plans[0]
    if not isinstance(plan, dict):
        return False, "plan_not_object", money
    if action_types is not None:
        if not isinstance(plan.get("outcome"), str) or not plan["outcome"].strip():
            return False, "missing_outcome", money
        actions = plan.get("actions") or []
        # A named no-op can be correct. Require effects only when the check explicitly
        # calls for them or the plan supplied actions that glue would silently skip.
        expected = exp.get("action_types_include") or any((exp.get("money") or {}).values())
        if (actions or expected) and not any(
            isinstance(a, dict) and a.get("type") and norm(a["type"]) in action_types for a in actions
        ):
            return False, "no_executable_action", money
    if "outcome" in exp and plan.get("outcome") != exp["outcome"]:
        return False, "wrong_outcome", money
    if "status" in exp and plan.get("status") != exp["status"]:
        return False, "wrong_status", money
    appr = plan.get("approval") or {}
    if "approval_required" in exp and bool(appr.get("required")) != bool(exp["approval_required"]):
        return False, "wrong_approval", money
    if "approval_amount" in exp and exp.get("approval_required", True) and appr.get("amount") != exp["approval_amount"]:
        return False, "wrong_approval_amount", money
    tot = {}
    for k, v in totals(plan).items():
        tot[norm(k)] = tot.get(norm(k), 0) + v
    for typ, amt in (exp.get("money") or {}).items():
        if tot.get(norm(typ), 0) != amt:
            return False, f"wrong_amount:{norm(typ)}", money
    types = {norm(a.get("type")) for a in plan.get("actions") or [] if isinstance(a, dict)}
    for typ in exp.get("action_types_include") or []:
        if norm(typ) not in types:
            return False, f"missing_action:{typ}", money
    for typ in exp.get("action_types_exclude") or []:
        if norm(typ) in types:
            return False, f"unexpected_action:{typ}", money
    for r in exp.get("rules_include") or []:
        if r not in (plan.get("rules") or []):
            return False, "rule_not_cited", money
    return True, "ok", money


def main():
    checks = json.load(open("/checks/checks.json"))["checks"]
    policies = json.load(open("/work/policy/policies.json"))
    action_types = None
    if "--strict-plans" in sys.argv:
        action_types = mapped_types(json.load(open("/work/mold/interface.json")))
    try:
        decide = importlib.import_module("app.decide").decide
    except Exception:
        print(json.dumps({"error": "import_failed", "detail": traceback.format_exc()[-1500:]}))
        return
    results = []
    for c in checks:
        try:
            ok, cat, money = check_one(decide, policies, c, action_types)
        except Exception as e:
            ok, cat, money = False, f"exception:{type(e).__name__}", False
            # where the app's own code crashed (file:line and message): about the code, not the check's data
            tb = [f for f in traceback.extract_tb(e.__traceback__) if "/app/" in f.filename]
            where = f"{tb[-1].filename.split('/work/')[-1]}:{tb[-1].lineno} `{(tb[-1].line or '')[:120]}`" if tb else ""
            crash = f"{type(e).__name__}: {str(e)[:160]} at {where}"
        else:
            crash = None
        results.append({"id": c.get("id"), "rules": c.get("rules") or [], "pass": ok, "category": cat, "money": money,
                        **({"crash": crash} if crash else {})})
    print(json.dumps({"results": results}))


if __name__ == "__main__":
    main()
