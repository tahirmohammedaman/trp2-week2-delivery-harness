"""Traffic channel: deliver calls and webhooks to the product's live version.

- Exactly-once answers: (run_id, product_id, request_id) is the key. A repeat returns the
  stored answer; a repeat that arrives while the first is in flight waits for it.
- Hold during a change: once a change order is accepted, deliveries whose virtual_now is at
  or after the change wait for the new version (up to HOLD_BUDGET_S). If it is not live in
  time they are answered `deferred` and finished by the new version as soon as it is live.
- Every answer records the version that served it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field

import httpx

from ..store import dumps, load_run_secrets, now_ms, store
from ..world.client import mark_closed, world_access
from ..world.mcp_http import retry_delay

log = logging.getLogger("traffic")

HOLD_BUDGET_S = 75.0       # hold for a change-over, out of a 120 s deadline
ANSWER_MARGIN_S = 6.0      # keep this much of the deadline for the relay reply
DEFAULT_DEADLINE_S = 60.0


@dataclass
class AppVersion:
    version: str
    port: int
    commit_sha: str | None = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"


@dataclass
class ChangeGate:
    order_id: str
    virtual_from: str | None
    started_ms: int
    live: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class ProductTraffic:
    run_id: str
    product_id: str
    offline: bool = False
    live: AppVersion | None = None
    live_event: asyncio.Event = field(default_factory=asyncio.Event)
    change: ChangeGate | None = None
    pending_webhooks: list[dict] = field(default_factory=list)


class TrafficRouter:
    def __init__(self):
        self.products: dict[tuple[str, str], ProductTraffic] = {}
        self._inflight: dict[tuple[str, str, str], asyncio.Future] = {}
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(130.0, connect=3.0))
        self._bg: set[asyncio.Task] = set()
        self._pending: set[tuple[str, str, str]] = set()

    # ---- registry -----------------------------------------------------------------
    def product(self, run_id: str | None, product_id: str) -> ProductTraffic:
        key = (run_id or "", product_id)
        p = self.products.get(key)
        if p is None:
            p = ProductTraffic(run_id=run_id or "", product_id=product_id)
            self.products[key] = p
        return p

    def products_for_run(self, run_id: str | None) -> list[ProductTraffic]:
        return [p for (r, _), p in self.products.items() if r == (run_id or "")]

    def set_offline(self, run_id: str, product_id: str) -> None:
        p = self.product(run_id, product_id)
        p.offline = True
        p.live_event.set()

    async def switch_live(self, run_id: str, product_id: str, app: AppVersion, restored: bool = False) -> None:
        """Blue-green switch: new requests go to `app` from now on; in-flight ones finish where they are.
        restored: the harness restarted and points traffic at the same live version again (not a release)."""
        p = self.product(run_id, product_id)
        old = p.live
        p.live = app
        p.live_event.set()
        store.event("traffic.restore" if restored else "traffic.switch", run_id, product_id=product_id, to=app.version,
                    frm=old.version if old else None, port=app.port)
        log.info("traffic: %s live -> %s (port %d)", product_id, app.version, app.port)
        # Only retry handoffs the product never acknowledged. Its own database owns the rest.
        for row in store.all("SELECT request_id, kind, virtual_now, payload FROM deliveries "
                             "WHERE run_id=? AND product_id=? AND served_by_version IS NULL "
                             "AND (status='deferred' OR status IS NULL)", (run_id, product_id)):
            key = (run_id, product_id, row["request_id"])
            if key not in self._inflight and key not in self._pending:
                args = {**row, "product_id": product_id, "payload": json.loads(row["payload"] or "{}")}
                self._defer_until_live(p, args, "resuming pending delivery")
        if p.pending_webhooks:
            queued, p.pending_webhooks = p.pending_webhooks, []
            for wh in queued:
                self._spawn(self._post_webhook(p, wh))

    def begin_change(self, run_id: str, product_id: str, order_id: str, virtual_from: str | None) -> None:
        p = self.product(run_id, product_id)
        if p.change and p.change.order_id == order_id:
            return
        p.change = ChangeGate(order_id=order_id, virtual_from=virtual_from, started_ms=now_ms())
        store.event("traffic.change_gate", run_id, product_id=product_id, order_id=order_id, virtual_from=virtual_from)

    def end_change(self, run_id: str, product_id: str, order_id: str) -> None:
        p = self.product(run_id, product_id)
        if p.change and p.change.order_id == order_id:
            p.change.live.set()
            store.event("traffic.change_live", run_id, product_id=product_id, order_id=order_id,
                        held_for_ms=now_ms() - p.change.started_ms)

    # ---- deliver --------------------------------------------------------------------
    async def deliver(self, run_id: str | None, args: dict, deadline_ms: int | None) -> dict:
        product_id = str(args.get("product_id") or "")
        order = store.one("SELECT run_id, world_mode FROM orders WHERE product_id=? ORDER BY created_ms DESC LIMIT 1",
                          (product_id,))
        if not run_id:
            run_id = order["run_id"] if order else ""
        if order is None or order["world_mode"] != "live":
            # unknown product or synthetic world (Check contract): nothing to act on
            if (run_id, product_id) not in self.products:
                self.set_offline(run_id, product_id)
        request_id = str(args.get("request_id") or "")
        key = (run_id, product_id, request_id)
        row = store.one("SELECT result FROM deliveries WHERE run_id=? AND product_id=? AND request_id=?", key)
        if row and row["result"]:
            return json.loads(row["result"])
        fut = self._inflight.get(key)
        if fut is not None:
            # same request in flight: wait for the first one's answer
            try:
                return await asyncio.wait_for(asyncio.shield(fut), timeout=self._remaining(deadline_ms))
            except asyncio.TimeoutError:
                return {"request_id": request_id, "status": "deferred", "summary": "still in progress"}
        fut = asyncio.get_running_loop().create_future()
        self._inflight[key] = fut
        store.execute(
            "INSERT OR IGNORE INTO deliveries(run_id, product_id, request_id, kind, virtual_now, payload, received_ms, deadline_ms)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (run_id, product_id, request_id, args.get("kind"), args.get("virtual_now"), dumps(args.get("payload")),
             now_ms(), deadline_ms),
        )
        try:
            result = await self._deliver_new(run_id, args, deadline_ms)
        except Exception as e:  # never fail a delivery answer: defer and log
            log.exception("deliver %s failed", request_id)
            result = self._defer_until_live(self.product(run_id, product_id), args,
                                            f"handoff failed ({type(e).__name__})", error=e)
        result["request_id"] = request_id
        store.execute(
            "UPDATE deliveries SET status=?, served_by_version=?, summary=?, result=?, answered_ms=? "
            "WHERE run_id=? AND product_id=? AND request_id=?",
            (result.get("status"), result.get("served_by_version"), result.get("summary"), json.dumps(result),
             now_ms(), *key),
        )
        if not fut.done():
            fut.set_result(result)
        self._inflight.pop(key, None)
        return result

    def _remaining(self, deadline_ms: int | None) -> float:
        if not deadline_ms:
            return DEFAULT_DEADLINE_S - ANSWER_MARGIN_S
        return max(0.5, (deadline_ms - now_ms()) / 1000.0 - ANSWER_MARGIN_S)

    async def _deliver_new(self, run_id: str, args: dict, deadline_ms: int | None) -> dict:
        product_id = str(args.get("product_id") or "")
        request_id = str(args.get("request_id") or "")
        p = self.product(run_id, product_id)
        if p.offline:
            return {"request_id": request_id, "status": "handled", "served_by_version": "offline",
                    "summary": "acknowledged (synthetic world: no services to act on)"}
        remaining = self._remaining(deadline_ms)
        t0 = time.monotonic()
        hold_budget = min(HOLD_BUDGET_S, remaining)
        held = False
        # 1. a version must be live
        if not p.live_event.is_set():
            held = True
            try:
                await asyncio.wait_for(p.live_event.wait(), timeout=hold_budget)
            except asyncio.TimeoutError:
                return self._defer_until_live(p, args, "no live version yet")
        # 2. tickets opened after a change order wait for the new version
        gate = p.change
        if gate and not gate.live.is_set() and _at_or_after(args.get("virtual_now"), gate.virtual_from):
            held = True
            left = hold_budget - (time.monotonic() - t0)
            try:
                await asyncio.wait_for(gate.live.wait(), timeout=max(0.1, left))
            except asyncio.TimeoutError:
                return self._defer_until_live(p, args, "held for the change order")
        if held:
            store.execute("UPDATE deliveries SET held_ms=? WHERE run_id=? AND product_id=? AND request_id=?",
                          (int((time.monotonic() - t0) * 1000), run_id, product_id, request_id))
        budget = remaining - (time.monotonic() - t0)
        return await self._call_app(p, args, budget)

    def _defer_until_live(self, p: ProductTraffic, args: dict, why: str, error: Exception | None = None) -> dict:
        key = (p.run_id, p.product_id, args["request_id"])
        if key not in self._pending:
            self._pending.add(key)
            self._spawn(self._finish_handoff(p, args, key, why, error))
        return {"request_id": args["request_id"], "status": "deferred",
                "summary": f"accepted; {why}; queued for delivery"}

    async def _finish_handoff(self, p: ProductTraffic, args: dict, key: tuple, why: str, error: Exception | None) -> None:
        try:
            access = world_access(p.run_id, load_run_secrets(p.run_id) or {})
            await p.live_event.wait()
            attempt = 0
            while not access.stopped and p.live:
                if error:
                    await asyncio.sleep(retry_delay(error, attempt))
                    attempt += 1
                    error = None
                    continue
                gate = p.change
                if gate and not gate.live.is_set() and _at_or_after(args.get("virtual_now"), gate.virtual_from):
                    await gate.live.wait()
                    continue
                try:
                    res = await self._call_app(p, args, 110.0)
                except (httpx.HTTPError, ValueError) as e:
                    error = e
                    continue
                version = res["served_by_version"]
                event = "deliver.handed_off_after_defer" if res["status"] == "deferred" else "deliver.finished_after_defer"
                store.event(event, p.run_id, request_id=args["request_id"], status=res["status"], version=version)
                # Keep the first relay answer stable even when the handoff succeeds later.
                store.execute("UPDATE deliveries SET served_by_version=?, summary=? "
                              "WHERE run_id=? AND product_id=? AND request_id=?",
                              (version, f"[deferred: {why}] then {res['status']} by {version}: {res.get('summary', '')}"[:2000],
                               *key))
                return
        finally:
            self._pending.discard(key)

    async def _call_app(self, p: ProductTraffic, args: dict, budget_s: float) -> dict:
        app = p.live
        assert app is not None
        body = {**args, "run_id": p.run_id, "budget_ms": int(max(1.0, budget_s - 1.0) * 1000)}
        r = await self._http.post(f"{app.base}/deliver", json=body, timeout=max(2.0, budget_s))
        r.raise_for_status()
        out = r.json()
        if not isinstance(out, dict) or out.get("status") not in ("handled", "deferred", "rejected"):
            raise ValueError("invalid product response")
        out.setdefault("served_by_version", app.version)
        out["request_id"] = args.get("request_id")
        if isinstance(out.get("summary"), str):
            out["summary"] = out["summary"][:2000]
        return out

    # ---- webhooks ---------------------------------------------------------------------
    async def on_webhook(self, item: dict) -> dict:
        wh = normalise_webhook(item)
        run_id = wh["run_id"] or ""
        prev = store.one("SELECT result FROM webhooks WHERE run_id=? AND webhook_id=?", (run_id, wh["webhook_id"]))
        if prev and prev["result"]:
            return json.loads(prev["result"])
        store.execute("INSERT OR IGNORE INTO webhooks(run_id, webhook_id, type, data, received_ms) VALUES (?,?,?,?,?)",
                      (run_id, wh["webhook_id"], wh["type"], dumps(wh["data"]), now_ms()))
        if run_id and wh["type"] in ("run.closed", "run.ended", "run.diverged", "run_closed", "run_diverged"):
            mark_closed(run_id)
        products = self.products_for_run(run_id)
        result = {"received": True, "status": 200}
        if not products:
            store.event("webhook.no_product", run_id, webhook_id=wh["webhook_id"], type=wh["type"])
        for p in products:
            if p.offline:
                continue
            if p.live is None:
                p.pending_webhooks.append(wh)
                continue
            # answer fast; the app processes it (and dedupes on event ids) in the background
            self._spawn(self._post_webhook(p, wh))
        store.execute("UPDATE webhooks SET result=?, routed_version=? WHERE run_id=? AND webhook_id=?",
                      (json.dumps(result), ",".join(p.live.version for p in products if p.live), run_id, wh["webhook_id"]))
        return result

    async def _post_webhook(self, p: ProductTraffic, wh: dict) -> None:
        for attempt in range(5):
            app = p.live
            if app is None:
                p.pending_webhooks.append(wh)
                return
            try:
                r = await self._http.post(f"{app.base}/webhook", json=wh, timeout=60)
                r.raise_for_status()
                store.event("webhook.routed", p.run_id, webhook_id=wh["webhook_id"], type=wh["type"],
                            version=app.version, result=r.json())
                return
            except (httpx.HTTPError, ValueError) as e:
                log.warning("webhook to %s failed: %s", app.version, e)
                await asyncio.sleep(0.5 * (2**attempt))

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)


def normalise_webhook(item: dict) -> dict:
    """Relay webhook items: accept the envelope wherever the relay puts it."""
    args = item.get("args") or {}
    body = None
    for k in ("body", "payload", "event", "webhook"):
        if isinstance(args.get(k), dict):
            body = args[k]
            break
        if isinstance(item.get(k), dict):
            body = item[k]
            break
    if body is None:
        body = args if args else item
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except json.JSONDecodeError:
            body = {"raw": body}
    headers = args.get("headers") or item.get("headers") or {}
    webhook_id = (item.get("webhook_id") or args.get("webhook_id") or headers.get("webhook-id")
                  or body.get("webhook_id") or body.get("id") or item.get("message_id"))
    data = body.get("data") if isinstance(body.get("data"), dict) else body
    return {
        "run_id": item.get("run_id") or args.get("run_id"),
        "webhook_id": str(webhook_id),
        "type": body.get("type") or args.get("type") or item.get("tool"),
        "timestamp": body.get("timestamp"),
        "data": data,
    }


def _at_or_after(virtual_now: str | None, virtual_from: str | None) -> bool:
    if not virtual_from:
        return True
    if not virtual_now:
        return True
    from datetime import datetime
    try:
        a = datetime.fromisoformat(str(virtual_now).replace("Z", "+00:00"))
        b = datetime.fromisoformat(str(virtual_from).replace("Z", "+00:00"))
        return a >= b
    except ValueError:
        return True
