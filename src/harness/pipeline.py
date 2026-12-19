"""The stage loop for an order. See orders.py for state handling.

Modes (HARNESS_PIPELINE_MODE):
  full     discovery -> mold -> repo/issue -> build -> gate -> deploy -> release   (default)
  explore  capture view/tools, ask each person their suggested questions, mark the build
           complete with no app and acknowledge deliveries; for learning a new world safely.
"""

from __future__ import annotations

import json
import logging
import os

from .store import load_run_secrets, store
from .world.client import World, run_dir, world_access
from .world.mcp_http import McpStopped

log = logging.getLogger("pipeline")


class Pipeline:
    def __init__(self, orders, traffic):
        self.orders = orders
        self.traffic = traffic
        self.mode = os.environ.get("HARNESS_PIPELINE_MODE", "full")
        self.worlds: dict[str, World] = {}

    def world(self, run_id: str, world: dict | None = None) -> World:
        w = self.worlds.get(run_id)
        if w is None:
            w = World(run_id, world or load_run_secrets(run_id) or {})
            self.worlds[run_id] = w
        return w

    async def resume(self) -> None:
        """Restore gates before traffic, then start orders that never entered a stage, and new-product orders
        stopped in discovery (nothing is built or pushed before the build stage, so discovery starts again:
        the same thing the outage loop does)."""
        from .deploy.supervisor import restore_live

        queued = []
        for order in store.all("SELECT * FROM orders WHERE world_mode='live' AND ((state='queued' "
                               "AND stage='accepted') OR (kind='new_product' AND state='discovering' "
                               "AND stage IN ('discovery', 'waiting'))) ORDER BY created_ms"):
            run_id = order["run_id"]
            world = load_run_secrets(run_id)
            if not world or any(world_access(run_id, world, key).stopped for key in ("factory_token", "app_token")):
                continue
            if order["kind"] == "change":
                self.traffic.begin_change(run_id, order["product_id"], order["order_id"], order["virtual_now"])
            queued.append((order, world))
        await restore_live(self)
        for order, world in queued:
            self.orders.spawn(order["run_id"], order["order_id"], {}, world)

    # ------------------------------------------------------------------------------------------
    async def run_new_product(self, order: dict, world: dict) -> None:
        if self.mode == "explore":
            return await self._explore(order, world)
        from .stages.new_product import run_new_product
        await run_new_product(self, order, world)

    async def run_change(self, order: dict, world: dict) -> None:
        if self.mode == "explore":
            return await self._explore_change(order)
        from .stages.change import run_change
        await run_change(self, order, world)

    # ------------------------------------------------------------------------------------------
    async def _explore(self, order: dict, world: dict) -> None:
        run_id, order_id, pid = order["run_id"], order["order_id"], order["product_id"]
        w = self.world(run_id, world)
        self.orders.set_state(run_id, order_id, "discovering", "explore", "capturing the world")
        await w.capture_tools()
        view = await w.view()
        from .discovery.interview import _people
        n = 0
        for person in _people(view):
            pid_ = person["id"]
            for q in (person.get("suggested_questions") or [])[:3]:
                try:
                    ans = await w.factory.call_retry("ask_person", {"persona_id": pid_, "question": q[:500]})
                except McpStopped:
                    raise
                except Exception as e:
                    ans = {"error": str(e)}
                store.execute("INSERT INTO conversations(run_id, order_id, persona_id, topic, question, answer, asked_ms)"
                              " VALUES (?,?,?,?,?,?,strftime('%s','now')*1000)",
                              (run_id, order_id, pid_, "explore", q, json.dumps(ans, default=str)))
                n += 1
        log.info("explore: asked %d questions", n)
        # practice services: list policies if present
        for tool, args in (("policy_list", {}),):
            try:
                res = await w.factory.call_retry(tool, args)
                (run_dir(run_id) / f"{tool}.json").write_text(json.dumps(res, indent=1, default=str))
            except McpStopped:
                raise
            except Exception as e:
                log.info("explore: %s -> %s", tool, e)
        self.traffic.set_offline(run_id, pid)
        res = await w.factory.call_retry("mark_build_complete", {
            "order_id": order_id,
            "release": {"product_id": pid, "version": "0.0.1", "notes": "exploration build: no app"},
        })
        store.event("release.marked", run_id, order_id=order_id, result=res)
        self.orders.set_state(run_id, order_id, "live", "released", "exploration release", release="0.0.1")

    async def _explore_change(self, order: dict) -> None:
        run_id, order_id = order["run_id"], order["order_id"]
        w = self.world(run_id)
        res = await w.factory.call_retry("report_change_live", {"order_id": order_id, "version": "0.0.2"})
        store.event("release.change_live", run_id, order_id=order_id, result=res)
        self.orders.set_state(run_id, order_id, "live", "released", "exploration change", release="0.0.2")
        self.traffic.end_change(run_id, order["product_id"], order_id)
