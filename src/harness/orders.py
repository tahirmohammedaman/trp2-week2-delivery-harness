"""Order manager: runs each order's pipeline in the background and keeps order_status current.

new_product: discovering -> building -> testing -> deploying -> live
change:      building -> testing -> deploying -> live (report_change_live)

In synthetic mode (Check contract: world.mcp_url is not https) no world call is made; the
order moves to live with a placeholder release so every tool can be exercised.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import traceback

from .store import now_ms, store

log = logging.getLogger("orders")


class OrderManager:
    def __init__(self, traffic):
        self.traffic = traffic
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}
        self.pipeline = None  # set by app.py (harness.pipeline.Pipeline)

    def product_for_run(self, run_id: str) -> str | None:
        row = store.one("SELECT product_id FROM orders WHERE run_id=? AND kind!='change' ORDER BY created_ms LIMIT 1", (run_id,))
        return row["product_id"] if row else None

    def set_state(self, run_id: str, order_id: str, state: str, stage: str | None = None, note: str | None = None,
                  release: str | None = None) -> None:
        sets, vals = ["state=?", "updated_ms=?"], [state, now_ms()]
        if stage is not None:
            sets.append("stage=?"); vals.append(stage)
        if note is not None:
            sets.append("note=?"); vals.append(note[:1000])
        if release is not None:
            sets.append("release=?"); vals.append(str(release))
        store.execute(f"UPDATE orders SET {', '.join(sets)} WHERE run_id=? AND order_id=?", (*vals, run_id, order_id))
        store.event("order.state", run_id, order_id=order_id, state=state, stage=stage, note=note, release=release)
        log.info("order %s/%s -> %s %s %s", run_id[:8], order_id, state, stage or "", note or "")

    def spawn(self, run_id: str, order_id: str, args_redacted: dict, world: dict) -> None:
        key = (run_id, order_id)
        if key in self._tasks and not self._tasks[key].done():
            return
        self._tasks[key] = asyncio.create_task(self._run(run_id, order_id, args_redacted, world))

    async def _run(self, run_id: str, order_id: str, args: dict, world: dict) -> None:
        order = store.one("SELECT * FROM orders WHERE run_id=? AND order_id=?", (run_id, order_id))
        assert order is not None
        try:
            if order["world_mode"] != "live":
                await self._run_synthetic(order)
            elif order["kind"] == "change":
                await self.pipeline.run_change(order, world)
            else:
                await self._new_product_through_outages(order, world)
        except Exception as e:
            log.exception("order %s failed", order_id)
            store.event("order.error", run_id, order_id=order_id, error=str(e), tb=traceback.format_exc()[-3000:])
            # A failed change keeps the current version live; only a failed new product is failed.
            if order["kind"] == "change":
                self.set_state(run_id, order_id, "failed", "error", f"change failed: {e}; previous version still live")
                self.traffic.end_change(run_id, order["product_id"], order_id)
            else:
                self.set_state(run_id, order_id, "failed", "error", str(e))

    async def _new_product_through_outages(self, order: dict, world: dict) -> None:
        """A world that stops answering (timeouts, 5xx) must not lose the order: wait and start again, for up
        to WORLD_OUTAGE_WAIT_S. Any other failure, or a world that answers with a refusal, fails as before."""
        from .world.mcp_http import McpError, McpTransportError
        wait_s = float(os.environ.get("WORLD_OUTAGE_WAIT_S", "2700"))
        t0, attempt = time.time(), 0
        while True:
            try:
                return await self.pipeline.run_new_product(order, world)
            except (McpTransportError, McpError) as e:
                transient = isinstance(e, McpTransportError) or any(
                    k in f"{getattr(e, 'code', '')} {e}".lower() for k in ("502", "503", "504", "timeout", "unavailable"))
                attempt += 1
                delay = min(300.0, 30.0 * 2 ** (attempt - 1))
                if not transient or time.time() - t0 + delay > wait_s:
                    raise
                store.event("order.world_outage", order["run_id"], order_id=order["order_id"], attempt=attempt,
                            error=str(e)[:300], retry_in_s=delay)
                self.set_state(order["run_id"], order["order_id"], "discovering", "waiting",
                               f"world not answering ({type(e).__name__}); starting again in {delay:.0f}s")
                await asyncio.sleep(delay)

    async def _run_synthetic(self, order: dict) -> None:
        run_id, order_id, pid = order["run_id"], order["order_id"], order["product_id"]
        self.traffic.set_offline(run_id, pid)
        if order["kind"] == "change":
            self.set_state(run_id, order_id, "building", "change", "synthetic world: no build")
            await asyncio.sleep(0.2)
            self.set_state(run_id, order_id, "live", "released", "synthetic world", release="1.1.0")
            self.traffic.end_change(run_id, pid, order_id)
        else:
            self.set_state(run_id, order_id, "discovering", "discovery", "synthetic world: no discovery")
            await asyncio.sleep(0.2)
            self.set_state(run_id, order_id, "live", "released", "synthetic world", release="1.0.0")
