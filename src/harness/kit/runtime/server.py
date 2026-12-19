"""Product HTTP server (one process per released version, on 127.0.0.1:$PORT).

  POST /deliver   {request_id, kind, virtual_now, payload, run_id, budget_ms}
  POST /webhook   {webhook_id, type, timestamp, data}
  GET  /health

The product's own code lives in app/handlers.py:
  async def handle_delivery(ctx, delivery: dict) -> dict      # {"status", "summary"}
  async def on_approval(ctx, hold: dict, decision: str, event: dict) -> None
  async def handle_event(ctx, event: dict) -> None            # optional: other webhooks
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import logging
import os
import sys
import time
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .context import Ctx
from .mcp_http import Access, McpError, McpHttpClient, McpStopped, McpTransportError, retry_delay, retryable
from .reader import Reader
from .store import Store, now_ms

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
log = logging.getLogger("product")

VERSION = os.environ.get("PRODUCT_VERSION", "0.0.0")
PRODUCT_ID = os.environ.get("PRODUCT_ID", "product")
RUN_ID = os.environ.get("RUN_ID", "local")
WORLD_URL = os.environ.get("WORLD_MCP_URL", "")
WORLD_TOKEN = os.environ.get("WORLD_TOKEN", "")
STATE_DB = os.environ.get("STATE_DB", str(ROOT / "state.sqlite"))

mold = json.loads((ROOT / "mold" / "mold.json").read_text())
policies = json.loads((ROOT / "policy" / "policies.json").read_text())
# app/handlers.py is optional: without it the generic plan executor (runtime/glue.py) runs gather/decide
handlers = importlib.import_module("app.handlers" if (ROOT / "app" / "handlers.py").exists() else "runtime.glue")

store = Store(STATE_DB)
run_dir = os.environ.get("WORLD_RUN_DIR")
access = Access(WORLD_TOKEN, Path(run_dir) if run_dir else None, os.environ.get("WORLD_EXPIRES_AT"))
world = McpHttpClient(WORLD_URL, WORLD_TOKEN, access=access, name=f"{PRODUCT_ID}-{VERSION}") if WORLD_URL else None
ctx = Ctx(store=store, world=world, run_id=RUN_ID, product_id=PRODUCT_ID, version=VERSION,
          policies=policies, mold=mold, reader=Reader())
_tasks: dict[str, asyncio.Task] = {}
_retry_at: dict[str, float] = {}  # request -> monotonic time its outage/crash retry is due
REVISIT_S = float(os.environ.get("PRODUCT_REVISIT_S", "300"))


RETRY_FOR_S = float(os.environ.get("PRODUCT_RETRY_FOR_S", "2700"))  # keep finishing work through a world outage


async def _run_delivery(d: dict) -> dict:
    t0 = time.monotonic()
    attempt = 0
    while True:
        try:
            access.check()
            out = await handlers.handle_delivery(ctx, d)
            break
        except McpStopped:
            # Leave interrupted work pending. No poll or retry with this credential.
            return {"status": "rejected", "summary": "run closed or token expired"}
        except Exception as e:
            attempt += 1
            if retryable(e):
                # saved decisions and keyed writes make a re-run safe: nothing is decided or done twice
                delay = retry_delay(e, attempt - 1)
                store.log(VERSION, "delivery.retry", request_id=d.get("request_id"), attempt=attempt, error=repr(e)[:300],
                          retry_in_s=delay)
                await asyncio.sleep(delay)
                if time.monotonic() - t0 < RETRY_FOR_S:
                    continue
                # Yield to the periodic recovery pass after a prolonged outage.
                _retry_at[d["request_id"]] = time.monotonic() + REVISIT_S
                return {"status": "deferred", "summary": "world unavailable, queued for retry"}
            log.exception("handle_delivery failed")
            store.log(VERSION, "delivery.error", request_id=d.get("request_id"), error=repr(e))
            if not isinstance(e, (McpError, McpTransportError)):
                _retry_at[d["request_id"]] = time.monotonic() + REVISIT_S
                return {"status": "deferred", "summary": f"queued for retry ({type(e).__name__})"}
            # a definite world refusal: recorded, handed to a person, never retried blindly (as before)
            out = {"status": "deferred", "summary": f"accepted; processing error recorded ({type(e).__name__})"}
            break
    if not isinstance(out, dict):
        out = {"status": "handled", "summary": str(out)}
    out.setdefault("status", "handled")
    out["summary"] = str(out.get("summary", ""))[:2000]
    # The handler's own answer is final (a deliberate "deferred", e.g. an approval hold, is finished by
    # the approval path, not by re-running the delivery). Only outage/crash returns above stay open.
    _retry_at.pop(d["request_id"], None)
    store.x("UPDATE requests SET final=?, done_ms=? WHERE request_id=? AND version=?",
            (json.dumps(out), now_ms(), d["request_id"], VERSION))
    return out


async def deliver(request: Request) -> JSONResponse:
    d = await request.json()
    rid = str(d["request_id"])
    prev = store.one("SELECT answer, final, version FROM requests WHERE request_id=?", (rid,))
    if prev and prev["answer"]:
        return JSONResponse(json.loads(prev["answer"]))
    if prev and prev["final"]:
        return JSONResponse({**json.loads(prev["final"]), "served_by_version": prev["version"]})
    if prev and prev["version"] != VERSION:
        return JSONResponse({"status": "deferred", "summary": "already processing", "served_by_version": prev["version"]})
    budget = max(1.0, (d.get("budget_ms") or 50000) / 1000.0)
    if rid not in _tasks:
        store.x("INSERT OR IGNORE INTO requests(request_id, kind, subject, virtual_now, version, received_ms) VALUES (?,?,?,?,?,?)",
                (rid, d.get("kind"), json.dumps(d.get("payload")), d.get("virtual_now"), VERSION, now_ms()))
        ctx.virtual_now = d.get("virtual_now") or ctx.virtual_now
        _tasks[rid] = asyncio.create_task(_run_delivery(d))
    task = _tasks[rid]
    try:
        out = await asyncio.wait_for(asyncio.shield(task), timeout=budget)
    except asyncio.TimeoutError:
        out = {"status": "deferred", "summary": "accepted; still working (service slow); will finish in the background"}
    answer = {**out, "served_by_version": VERSION}
    store.x("UPDATE requests SET answer=? WHERE request_id=? AND answer IS NULL", (json.dumps(answer), rid))
    row = store.one("SELECT answer FROM requests WHERE request_id=?", (rid,))
    return JSONResponse(json.loads(row["answer"]))


async def webhook(request: Request) -> JSONResponse:
    ev = await request.json()
    wid = str(ev.get("webhook_id") or "")
    if wid:
        if store.one("SELECT 1 FROM webhooks WHERE webhook_id=?", (wid,)):
            return JSONResponse({"ok": True, "duplicate": True})
        store.x("INSERT OR IGNORE INTO webhooks(webhook_id, type, data, received_ms, version) VALUES (?,?,?,?,?)",
                (wid, ev.get("type"), json.dumps(ev.get("data")), now_ms(), VERSION))
    asyncio.create_task(_handle_event(ev))
    return JSONResponse({"ok": True})


async def _handle_event(ev: dict) -> None:
    try:
        data = ev.get("data") or {}
        if ev.get("type") == "approval.decided" and data.get("approval_id"):
            known = await ctx.resolve_approval(str(data["approval_id"]), str(data.get("decision", "")), ev, handlers.on_approval)
            store.log(VERSION, "approval.event", approval_id=data["approval_id"], decision=data.get("decision"), known=known)
        elif hasattr(handlers, "handle_event"):
            await handlers.handle_event(ctx, ev)
        store.x("UPDATE webhooks SET done_ms=? WHERE webhook_id=?", (now_ms(), str(ev.get("webhook_id") or "")))
    except Exception as e:
        log.exception("event failed")
        store.log(VERSION, "event.error", error=repr(e), event=ev)


async def _reconcile_loop() -> None:
    """Approval decisions can arrive before our own hold is written, or be lost: reconcile."""
    while not access.stopped:
        await asyncio.sleep(3)
        try:
            for o in ctx.orphans():
                ev = o["event"]
                await ctx.resolve_approval(o["approval_id"], str((ev.get("data") or {}).get("decision", "")), ev,
                                           handlers.on_approval)
            if world is not None:
                for h in ctx.pending_holds():
                    if now_ms() - (h["created_ms"] or 0) < 20000:
                        continue
                    try:
                        st = await ctx.read("teamchat_get_approval", {"approval_id": h["approval_id"]}, attempts=2)
                    except McpStopped:
                        return
                    except Exception:
                        continue
                    status = _status_of(st)
                    if status in ("approved", "rejected"):
                        ev = {"type": "approval.decided", "data": {"approval_id": h["approval_id"], "decision": status},
                              "source": "poll"}
                        await ctx.resolve_approval(h["approval_id"], status, ev, handlers.on_approval)
        except McpStopped:
            return
        except Exception:
            log.exception("reconcile failed")


def _status_of(st) -> str:
    if isinstance(st, dict):
        for k in ("status", "decision", "state"):
            if isinstance(st.get(k), str):
                return st[k]
        for v in st.values():
            if isinstance(v, dict):
                s = _status_of(v)
                if s:
                    return s
    return ""


async def health(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True, "version": VERSION, "product_id": PRODUCT_ID,
                         "policies": [p.get("version") for p in policies]})


def _resume(rows: list[dict]) -> None:
    for r in rows:
        rid = r["request_id"]
        task = _tasks.get(rid)
        if task and (not task.done() or _retry_at.get(rid, float("inf")) > time.monotonic()):
            continue
        try:
            payload = json.loads(r["subject"] or "{}")
        except ValueError:
            payload = {}
        d = {"request_id": rid, "kind": r["kind"], "virtual_now": r["virtual_now"], "payload": payload, "run_id": RUN_ID}
        ctx.virtual_now = d["virtual_now"] or ctx.virtual_now
        store.log(VERSION, "delivery.resumed", request_id=rid, from_version=r["version"])
        _tasks[rid] = asyncio.create_task(_run_delivery(d))


async def _resume_loop() -> None:
    """Resume pending work immediately and revisit deferrals after the active retry window."""
    started = now_ms()
    while not access.stopped:
        try:
            _resume(store.all("SELECT * FROM requests WHERE final IS NULL AND version=?", (VERSION,)))
            # Allow the previous process to drain before claiming its unfinished requests.
            old = store.all("SELECT * FROM requests WHERE final IS NULL AND version<>? AND received_ms < ?",
                            (VERSION, now_ms() - 300_000)) if now_ms() - started > 150_000 else []
            mine = []
            for r in old:
                if store.x("UPDATE requests SET version=? WHERE request_id=? AND version=? AND final IS NULL",
                           (VERSION, r["request_id"], r["version"])).rowcount:
                    mine.append(r)
            _resume(mine)
        except Exception:
            log.exception("resume failed")
        await asyncio.sleep(30)


@contextlib.asynccontextmanager
async def _lifespan(_app):
    task = asyncio.create_task(_reconcile_loop())
    resume = asyncio.create_task(_resume_loop())
    try:
        yield
    finally:
        task.cancel()
        resume.cancel()


app = Starlette(routes=[Route("/deliver", deliver, methods=["POST"]), Route("/webhook", webhook, methods=["POST"]),
                        Route("/health", health)], lifespan=_lifespan)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8100")), log_level="warning")


if __name__ == "__main__":
    main()
