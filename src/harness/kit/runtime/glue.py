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
READING_INSTRUCTIONS: str = (str(IFACE.get("reading_instructions") or "").strip()
                             or "Classify the customer's message for the fields of the schema.")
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
    """The thing a delivery is about, stable across re-deliveries (which carry a NEW request_id).
    A ticket or case id when there is one; for a scheduled job, its kind and payload (job, week, ...)."""
    p = delivery.get("payload") or {}
    for k in ("ticket_id", "case_id", "subject"):
        if p.get(k):
            return str(p[k])
    kind = str(delivery.get("kind") or "")
    if is_job(delivery):
        parts = [f"{k}={p[k]}" for k in sorted(p) if k != "repeat_of" and isinstance(p[k], (str, int, float)) and p[k] != ""]
        return ":".join(["job", kind.split(".", 1)[-1]] + parts)
    for k in ("order_id",):
        if p.get(k):
            return str(p[k])
    for k, v in p.items():
        if k.endswith("_id") and v and k != "repeat_of":
            return str(v)
    if p:
        parts = [f"{k}={p[k]}" for k in sorted(p) if k != "repeat_of" and isinstance(p[k], (str, int, float))]
        if parts:
            return ":".join([kind or "delivery"] + parts)
    return str(delivery.get("request_id"))


def is_job(delivery: dict) -> bool:
    """Scheduled work (schedule.packing_report, schedule.daily_summary, ...): no customer wrote it."""
    kind = str(delivery.get("kind") or "")
    p = delivery.get("payload") or {}
    return kind.startswith("schedule.") or ("job" in p and not p.get("ticket_id"))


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


async def _execute(ctx, actions: list, *, facts: dict, plan: dict, subject: str, phase: str, depth: int = 0,
                   money_seen: dict | None = None) -> list:
    done = []
    seen: dict[str, int] = {}
    money_seen = {} if money_seen is None else money_seen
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
        try:
            res = await ctx.act(spec["tool"], args, key=key)
        except Exception as e:  # a definite refusal (McpError): only a plan fallback may continue the case
            if not (isinstance(a.get("on_error"), list) and a["on_error"]) or _no_answer(e):
                raise  # the world did not answer (timeout, 5xx): not a refusal; the delivery is re-run later
            res = {"error": getattr(e, "code", None) or type(e).__name__, "message": str(e)[:300]}
        ok = not failed(res)
        done.append({"type": a["type"], "tool": spec["tool"], "key": key, "ok": ok})
        if not ok:
            ctx.store.log(ctx.version, "glue.action_failed", subject=subject, action=a, phase=phase,
                          result=res if isinstance(res, dict) else str(res))
            fallback = a.get("on_error")
            if isinstance(fallback, list) and fallback and depth < 2:
                # the world refused this step (e.g. a replacement out of stock): the plan's fallback replaces
                # the rest of this branch, so the customer is not told about a step that did not happen
                done += await _execute(ctx, fallback, facts=facts, plan=plan, subject=subject,
                                       phase=f"{phase}-onerr{idx}", depth=depth + 1, money_seen=money_seen)
                break
    return done


def _no_answer(e: BaseException) -> bool:
    from .context import _retryable
    from .mcp_http import McpError, McpTransportError
    return isinstance(e, McpTransportError) or (isinstance(e, McpError) and _retryable(e))


def failed(res) -> bool:
    """A world answer that reports an error, even inside a successful envelope ({"error": "out_of_stock"})."""
    if not isinstance(res, dict):
        return False
    if res.get("ignored"):
        return False
    if res.get("error") or res.get("ok") is False or res.get("isError") or res.get("status") == "error":
        return True
    return False


async def handle_delivery(ctx, delivery: dict) -> dict:
    subject = _subject(delivery)
    saved = ctx.decision(subject)
    if saved is None:
        facts = await _gather(ctx, delivery)
        if not isinstance(facts, dict):
            facts = {"value": facts}
        text = ctx._texts.get(subject, "")
        if is_job(delivery) and not text.strip():
            # scheduled work has no customer text: nothing for a model to read
            reading = {"_model": "none", "no_customer_text": True, "intent": "scheduled_job", "confidence": 1.0}
        else:
            reading = await ctx.read_text(subject, text, schema=READING_SCHEMA,
                                          instructions=READING_INSTRUCTIONS)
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
