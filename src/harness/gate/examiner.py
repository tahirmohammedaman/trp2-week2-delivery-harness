"""Examiner: writes holdout checks from the mold, on a different model family from the builder.

Checks are stored in the checks repository (never in the product repo, never shown to the
builder). Each check is (facts, reading, policy version) -> expected plan properties, against
the interface the plan stage fixed. Mold examples become checks first; then boundaries, exact
limits, approval paths, hand-offs, injection text, and the after-change policy.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from ..stages.router import call_stage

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
    iface = {k: interface.get(k) for k in ("facts_schema", "reading_schema", "plan_schema", "action_tools", "param_names")}
    user = json.dumps({"MOLD": _condense(mold), "POLICIES": policies, "INTERFACE": iface}, indent=1)
    sc = await call_stage("examine", SYSTEM, user, run_id=run_id, product_id=product_id, order_id=order_id,
                          max_tokens=30000, temperature=0.2, note=f"checks {tag}")
    data = sc.result.data if isinstance(sc.result.data, dict) else {}
    checks = [c for c in data.get("checks", []) if isinstance(c, dict) and isinstance(c.get("facts"), dict)]
    valid, dropped = _validate(checks, interface.get("facts_schema") or {})
    out = {"product_id": product_id, "run_id": run_id, "tag": tag, "examiner_model": f"{sc.result.provider}/{sc.result.model}",
           "checks": valid, "dropped": dropped}
    d = checks_dir / product_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "checks.json").write_text(json.dumps(out, indent=1))
    (d / f"checks-{tag}.json").write_text(json.dumps(out, indent=1))
    log.info("examiner: %d checks (%d dropped)", len(valid), len(dropped))
    return out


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
