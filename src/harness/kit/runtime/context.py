"""The context a product's handlers get. Generic: it knows nothing about refunds.

Guarantees it gives the product code:
- ctx.read(tool, args): world read with retry, backoff and jitter on 503-like errors.
- ctx.act(tool, args, key=...): a world write done at most once per key. The key is scoped by
  run and must be built from stable ids (ticket, action, line), never from a request id or a
  version. The world also gets it as idempotency_key, so a retry after a timeout is safe.
- ctx.request_approval(...): asks for approval and parks a plan until approval.decided.
- ctx.decision(subject) / ctx.save_decision(...): the first decision for a subject is final;
  a re-delivered request gets the same decision.
- ctx.read_text(...): a model reads customer text into a fixed schema (cached per subject).
- ctx.policy_at(when): the policy version in force at a moment (by ticket open time).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .mcp_http import McpError, McpHttpClient, McpTransportError
from .store import Store, now_ms

log = logging.getLogger("runtime")


class Ctx:
    def __init__(self, *, store: Store, world: McpHttpClient | None, run_id: str, product_id: str, version: str,
                 policies: list[dict], mold: dict, reader=None):
        self.store = store
        self.world = world
        self.run_id = run_id
        self.product_id = product_id
        self.version = version
        self._texts: dict[str, str] = {}  # id -> top-level text of the last record read with that id
        self.policies = sorted(policies, key=lambda p: (p.get("effective_from") or ""))
        self.mold = mold
        self.reader = reader
        self.tz = ZoneInfo(mold.get("timezone") or "UTC")
        self.virtual_now: str | None = None
        self._approval_locks: dict[str, asyncio.Lock] = {}

    # ---- world ---------------------------------------------------------------------
    async def read(self, tool: str, args: dict | None = None, *, attempts: int = 8) -> Any:
        return await self._call(tool, args or {}, attempts=attempts)

    async def act(self, tool: str, args: dict, *, key: str, attempts: int = 8) -> Any:
        """At most once per key. Returns the first result for the key."""
        full_key = self.scoped_key(key)
        prev = self.store.one("SELECT result, error FROM effects WHERE key=?", (full_key,))
        if prev and prev["result"] is not None:
            return json.loads(prev["result"])
        a = dict(args)
        a["idempotency_key"] = full_key
        try:
            res = await self._call(tool, a, attempts=attempts)
        except McpError as e:
            # a definite refusal (e.g. exceeds_remaining): record it, do not retry blindly
            self.store.x("INSERT OR REPLACE INTO effects(key, tool, args, result, error, at_ms, version) VALUES (?,?,?,?,?,?,?)",
                         (full_key, tool, json.dumps(a), None, f"{e.code}: {e.message}", now_ms(), self.version))
            if tool.endswith("set_status") and not _retryable(e):
                # a refused status value must not abort the money, reply and note actions of the same case
                self.store.log(self.version, "status.refused", tool=tool, args=_safe(a), error=f"{e.code}: {e.message}")
                return {"error": e.code, "message": e.message, "ignored": True}
            raise
        self.store.x("INSERT OR REPLACE INTO effects(key, tool, args, result, error, at_ms, version) VALUES (?,?,?,?,?,?,?)",
                     (full_key, tool, json.dumps(a), json.dumps(res, default=str), None, now_ms(), self.version))
        return res

    def scoped_key(self, key: str) -> str:
        raw = f"{self.run_id}:{key}"
        if len(raw) <= 190:
            return raw
        return f"{self.run_id[:36]}:{hashlib.sha256(key.encode()).hexdigest()[:40]}"

    def done(self, key: str) -> bool:
        r = self.store.one("SELECT result FROM effects WHERE key=?", (self.scoped_key(key),))
        return bool(r and r["result"] is not None)

    async def _call(self, tool: str, args: dict, *, attempts: int) -> Any:
        if self.world is None:
            raise McpTransportError("no world configured")
        last: Exception | None = None
        for i in range(attempts):
            try:
                res = await self.world.call(tool, args)
                self.store.log(self.version, "world.call", tool=tool, args=_safe(args), result=res)
                out = _unwrap(res)
                if isinstance(out, dict) and isinstance(out.get("text"), str) and out["text"].strip():
                    for v in args.values():
                        if isinstance(v, str) and v and len(v) < 80:
                            self._texts[v] = out["text"]
                return out
            except McpTransportError as e:
                last = e
            except McpError as e:
                if not _retryable(e):
                    self.store.log(self.version, "world.error", tool=tool, args=_safe(args), code=e.code, message=e.message)
                    raise
                last = e
            delay = random.uniform(0.2, min(6.0, 0.5 * 2**i))
            log.info("retry %s in %.1fs (%s)", tool, delay, last)
            await asyncio.sleep(delay)
        assert last is not None
        raise last

    # ---- decisions (consistency on re-delivery) --------------------------------------
    def decision(self, subject: str) -> dict | None:
        r = self.store.one("SELECT decision FROM decisions WHERE subject=?", (subject,))
        return json.loads(r["decision"]) if r else None

    def save_decision(self, subject: str, decision: dict, policy_version: str | None = None) -> dict:
        self.store.x("INSERT OR IGNORE INTO decisions(subject, decision, policy_version, at_ms, version) VALUES (?,?,?,?,?)",
                     (subject, json.dumps(decision, default=str), policy_version, now_ms(), self.version))
        return self.decision(subject)  # the first one wins

    # ---- approvals ---------------------------------------------------------------------
    async def request_approval(self, *, subject: str, amount: int, reason: str, key: str, plan: dict,
                               channel: str | None = None, tool: str = "teamchat_request_approval") -> str:
        """Ask for approval once; park `plan` until approval.decided. Returns the approval id."""
        channel = channel or self.mold.get("approval_channel") or "approvals"
        res = await self.act(tool, {"channel": channel, "subject": subject, "amount": int(amount), "reason": reason[:2000]},
                             key=key)
        approval_id = _find_id(res, ("approval_id", "id"))
        if not approval_id:
            raise RuntimeError(f"no approval id in {res!r}")
        self.store.x("INSERT OR IGNORE INTO holds(approval_id, subject, plan, state, created_ms, version) VALUES (?,?,?,?,?,?)",
                     (approval_id, subject, json.dumps(plan, default=str), "pending", now_ms(), self.version))
        return approval_id

    def hold_for(self, subject: str) -> dict | None:
        r = self.store.one("SELECT * FROM holds WHERE subject=? ORDER BY created_ms DESC LIMIT 1", (subject,))
        if r:
            r["plan"] = json.loads(r["plan"])
        return r

    async def resolve_approval(self, approval_id: str, decision: str, event: dict, on_approval) -> bool:
        """Run on_approval once per approval id. Returns False when the id is not known (yet)."""
        lock = self._approval_locks.setdefault(approval_id, asyncio.Lock())
        async with lock:
            h = self.store.one("SELECT * FROM holds WHERE approval_id=?", (approval_id,))
            if not h:
                self.store.x("INSERT OR IGNORE INTO orphan_events(approval_id, event, at_ms) VALUES (?,?,?)",
                             (approval_id, json.dumps(event, default=str), now_ms()))
                return False
            if h["state"] != "pending":
                return True  # already acted on: a duplicate decision changes nothing
            h["plan"] = json.loads(h["plan"])
            await on_approval(self, h, decision, event)
            self.store.x("UPDATE holds SET state=?, decision=?, resolved_ms=? WHERE approval_id=?",
                         ("resolved", decision, now_ms(), approval_id))
            self.store.x("DELETE FROM orphan_events WHERE approval_id=?", (approval_id,))
            return True

    def orphans(self) -> list[dict]:
        rows = self.store.all("SELECT o.approval_id, o.event FROM orphan_events o JOIN holds h ON h.approval_id=o.approval_id"
                              " WHERE h.state='pending'")
        return [{"approval_id": r["approval_id"], "event": json.loads(r["event"])} for r in rows]

    def pending_holds(self) -> list[dict]:
        return self.store.all("SELECT approval_id, subject, created_ms FROM holds WHERE state='pending'")

    # ---- reading customer text ------------------------------------------------------------
    async def read_text(self, subject: str, text: str, *, schema: dict, instructions: str) -> dict:
        if not (text or "").strip():
            # safety net: the record for this subject was read earlier; its top-level text is the customer's message
            text = self._texts.get(str(subject), "") or text
        h = hashlib.sha256((text or "").encode()).hexdigest()
        r = self.store.one("SELECT reading FROM readings WHERE subject=?", (subject,))
        if r:
            return json.loads(r["reading"])
        if self.reader is None:
            reading = {"_model": "none", "confidence": 0.0}
        else:
            reading = await self.reader.read(text, schema=schema, instructions=instructions)
        self.store.x("INSERT OR IGNORE INTO readings(subject, text_hash, reading, model, at_ms) VALUES (?,?,?,?,?)",
                     (subject, h, json.dumps(reading), reading.get("_model"), now_ms()))
        r = self.store.one("SELECT reading FROM readings WHERE subject=?", (subject,))
        return json.loads(r["reading"])

    # ---- policy and time ----------------------------------------------------------------------
    def policy_at(self, when: str | datetime | None) -> dict:
        """The policy in force at `when` (ISO time). Earlier tickets keep the earlier policy."""
        t = to_dt(when) if when else None
        chosen = self.policies[0]
        for p in self.policies:
            ef = p.get("effective_from")
            if not ef or (t is not None and to_dt(ef) <= t):
                chosen = p
        return chosen

    def local_date(self, when: str | datetime) -> date:
        return to_dt(when).astimezone(self.tz).date()

    def days_between(self, start: str | datetime, end: str | datetime) -> int:
        """Whole days from start's local date to end's local date (start day is day 0)."""
        s = to_date_local(start, self.tz)
        e = to_date_local(end, self.tz)
        return (e - s).days

    def log(self, kind: str, **data: Any) -> None:
        self.store.log(self.version, kind, **data)


# ---- helpers ---------------------------------------------------------------------------
def round_half_up(numerator: int, denominator: int) -> int:
    """Integer division rounded half up (for non-negative values): money in minor units."""
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    q, r = divmod(int(numerator), int(denominator))
    return q + (1 if 2 * r >= denominator else 0)


def to_dt(v: str | datetime) -> datetime:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    s = str(v).strip().replace("Z", "+00:00")
    if len(s) == 10:  # a bare date
        return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def to_date_local(v: str | datetime | date, tz: ZoneInfo) -> date:
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    s = str(v).strip() if not isinstance(v, datetime) else None
    if s is not None and len(s) == 10:  # a bare date is already a local calendar date
        return date.fromisoformat(s)
    return to_dt(v).astimezone(tz).date()


_OUTER = {"ok", "data", "meta", "error", "grade", "tool"}
_INNER = {"status", "replayed", "response", "tool", "ok", "meta", "request_id"}


def _unwrap(res: Any) -> Any:
    """The tool's own answer, without transport envelopes. Seen in the worlds:
    {"ok": true, "data": {...}, "error": null, "grade": null} around
    {"status": "ok", "replayed": false, "response": {...}, "tool": "..."}; either may be absent."""
    for _ in range(4):
        if isinstance(res, dict) and "data" in res and set(res) <= _OUTER and isinstance(res["data"], (dict, list)):
            res = res["data"]
        elif isinstance(res, dict) and "response" in res and set(res) <= _INNER and ("replayed" in res or "status" in res):
            res = res["response"]
        else:
            break
    return res


def _find_id(res: Any, names: tuple[str, ...]) -> str | None:
    if isinstance(res, dict):
        for n in names:
            if res.get(n):
                return str(res[n])
        for v in res.values():
            if isinstance(v, dict):
                f = _find_id(v, names)
                if f:
                    return f
    return None


def _retryable(e: McpError) -> bool:
    t = f"{e.code} {e.message}".lower()
    return any(k in t for k in ("503", "unavailable", "timeout", "temporar", "429", "rate", "502", "504", "overload", "brownout"))


def _safe(args: dict) -> dict:
    return {k: v for k, v in args.items() if "token" not in k and "secret" not in k}
