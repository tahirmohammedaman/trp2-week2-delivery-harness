"""Generic delivery handling: gather -> read -> decide -> execute the plan, exactly once.

The product's client-specific logic is app/gather.py (world reads -> facts) and app/decide.py
(pure: facts, reading, policy -> plan). This module is the same for every client: it runs them,
saves the first decision per subject (a re-delivery gets the same decision), executes each plan
action through the interface's `action_tools` with a stable idempotency key, and parks the plan
behind an approval when the plan says one is required.
"""

from __future__ import annotations

import importlib
import json
import logging
import re
import string
from pathlib import Path

log = logging.getLogger("glue")

ROOT = Path(__file__).resolve().parents[1]
_iface_path = ROOT / "mold" / "interface.json"
IFACE: dict = json.loads(_iface_path.read_text()) if _iface_path.exists() else {}
ACTION_TOOLS: dict = IFACE.get("action_tools") or {}
READING_SCHEMA: dict = IFACE.get("reading_schema") or {"type": "object"}
TIME_KEYS = ("ticket_created_at", "opened_at", "created_at", "ticket_opened_at", "request_created_at")

_gather = importlib.import_module("app.gather").gather
_decide = importlib.import_module("app.decide").decide


def _norm(t) -> str:
    t = str(t or "").strip().lower()
    for pre in ("payments_", "payment_", "helpdesk_", "teamchat_", "chat_", "policy_"):
        if t.startswith(pre):
            return t[len(pre):]
    return t


def _spec(action_type: str) -> dict | None:
    if action_type in ACTION_TOOLS:
        return ACTION_TOOLS[action_type]
    n = _norm(action_type)
    for k, v in ACTION_TOOLS.items():
        if _norm(k) == n or _norm((v or {}).get("tool")) == n:
            return v
    return None


def _subject(delivery: dict) -> str:
    p = delivery.get("payload") or {}
    for k in ("ticket_id", "case_id", "order_id", "subject"):
        if p.get(k):
            return str(p[k])
    for k, v in p.items():
        if k.endswith("_id") and v and k != "repeat_of":
            return str(v)
    return str(delivery.get("request_id"))


def _dig(obj, path: str):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _resolve(src, *, action: dict, facts: dict, plan: dict, subject: str):
    """An args value is "action.x", "facts.x", "plan.x", "subject", or a literal."""
    if isinstance(src, str):
        for prefix, base in (("action.", action), ("facts.", facts), ("plan.", plan)):
            if src.startswith(prefix):
                v = _dig(base, src[len(prefix):])
                if v is None and prefix != "action.":
                    v = _dig(action, src.split(".", 1)[1])
                return v
        if src == "subject":
            return subject
    return src


def _is_money(tool: str) -> bool:
    t = tool.lower()
    return any(w in t for w in ("refund", "credit")) and "get" not in t and "list" not in t


def _opened_at(facts: dict):
    """When the ticket was opened: a time key at the top of facts, else inside a nested record
    (facts["ticket"]["created_at"]). The policy in force is chosen by this time, not the delivery's."""
    if not isinstance(facts, dict):
        return None
    for k in TIME_KEYS:
        if isinstance(facts.get(k), str) and facts[k]:
            return facts[k]
    for name in ("ticket", "request", "case", "message"):
        sub = facts.get(name)
        if isinstance(sub, dict):
            for k in TIME_KEYS:
                if isinstance(sub.get(k), str) and sub[k]:
                    return sub[k]
    return None


def _key(spec: dict, *, action: dict, facts: dict, subject: str, idx: int, atype: str, plan: dict | None = None) -> str:
    """Idempotency key from the plan's recipe. Fields: bare names (facts, then the action), dotted refs
    (facts.x.y, action.x, plan.x) and subject. Unknown fields become empty; the key never raises."""
    tmpl = str((spec or {}).get("key") or f"{{subject}}:{atype}:{idx}")
    roots = {"facts": facts or {}, "action": action or {}, "plan": plan or {}}

    def field(m):
        name = m.group(1).split("!")[0].split(":")[0].strip()
        try:
            if name in ("subject", "ticket_id") and not (facts or {}).get(name):
                v = subject
            elif "." in name and name.split(".", 1)[0] in roots:
                head, rest = name.split(".", 1)
                v = _dig(roots[head], rest)
            else:
                v = (action or {}).get(name, (facts or {}).get(name))
        except Exception:
            v = None
        return "" if v is None or isinstance(v, (dict, list)) else str(v)

    try:
        key = re.sub(r"\{([^{}]+)\}", field, tmpl)
    except Exception:
        key = f"{subject}:{atype}:{idx}"
    if not key.strip(":") or key.strip(":") == tmpl.strip(":") and "{" in tmpl:
        key = f"{subject}:{atype}:{idx}"
    if subject and subject not in key:
        key = f"{subject}:{key}"  # a key must name the ticket, or two tickets could share one effect
    return re.sub(r":+$", "", key) or f"{subject}:{atype}:{idx}"


async def _execute(ctx, actions: list, *, facts: dict, plan: dict, subject: str, phase: str) -> list:
    done = []
    seen: dict[str, int] = {}
    money_seen: dict[str, bool] = {}
    for idx, a in enumerate(actions or []):
        if not isinstance(a, dict) or not a.get("type"):
            continue
        spec = _spec(a["type"])
        if not spec or not spec.get("tool"):
            ctx.store.log(ctx.version, "glue.unknown_action", subject=subject, action=a)
            continue
        tool = str(spec["tool"])
        if _is_money(tool):
            # at most one refund and one credit per case and phase: a second one is a duplicate money movement
            if money_seen.get(tool):
                ctx.store.log(ctx.version, "glue.money_dropped", subject=subject, action=a, phase=phase,
                              reason="second money movement of one kind in one case")
                continue
            money_seen[tool] = True
        args = {k: _resolve(v, action=a, facts=facts, plan=plan, subject=subject) for k, v in (spec.get("args") or {}).items()}
        args = {k: v for k, v in args.items() if v is not None}
        key = _key(spec, action=a, facts=facts, subject=subject, idx=idx, atype=a["type"], plan=plan)
        n = seen.get(key, 0)
        seen[key] = n + 1
        if n:
            key = f"{key}:{n}"
        if phase != "main":
            key = f"{key}:{phase}"
        res = await ctx.act(spec["tool"], args, key=key)
        done.append({"type": a["type"], "tool": spec["tool"], "key": key, "ok": not (isinstance(res, dict) and res.get("error"))})
    return done


async def handle_delivery(ctx, delivery: dict) -> dict:
    subject = _subject(delivery)
    saved = ctx.decision(subject)
    if saved is None:
        facts = await _gather(ctx, delivery)
        if not isinstance(facts, dict):
            facts = {"value": facts}
        text = ctx._texts.get(subject, "")
        reading = await ctx.read_text(subject, text, schema=READING_SCHEMA,
                                      instructions="Classify the customer's message for the fields of the schema.")
        when = _opened_at(facts) or delivery.get("virtual_now")
        policy = ctx.policy_at(when)
        plan = _decide(facts, reading, policy)
        if not isinstance(plan, dict):
            raise TypeError("decide() must return a dict plan")
        saved = ctx.save_decision(subject, {"plan": plan, "facts": facts, "reading": reading},
                                  str(policy.get("version")))
    plan, facts = saved.get("plan") or saved, saved.get("facts") or {}
    actions = plan.get("actions") or []
    appr = plan.get("approval") or {}
    if appr.get("required"):
        aid = await ctx.request_approval(subject=f"{subject}: {plan.get('outcome', '')}"[:200],
                                         amount=int(appr.get("amount") or 0), reason=str(appr.get("reason") or ""),
                                         key=f"{subject}:approval", plan={"plan": plan, "facts": facts, "subject": subject})
        return {"status": "handled", "summary": f"{subject}: approval requested ({aid}); {plan.get('outcome')} held"}
    done = await _execute(ctx, actions, facts=facts, plan=plan, subject=subject, phase="main")
    return {"status": "handled", "summary": f"{subject}: {plan.get('outcome')} ({len(done)} actions)"}


async def on_approval(ctx, hold: dict, decision: str, event: dict) -> None:
    held = hold.get("plan") if isinstance(hold.get("plan"), dict) else hold
    if isinstance(held, str):
        held = json.loads(held)
    plan, facts, subject = held.get("plan") or {}, held.get("facts") or {}, held.get("subject") or ""
    if str(decision).lower() in ("approved", "approve", "yes", "accepted"):
        await _execute(ctx, plan.get("actions") or [], facts=facts, plan=plan, subject=subject, phase="main")
    else:
        await _execute(ctx, plan.get("on_reject") or [], facts=facts, plan=plan, subject=subject, phase="rejected")
