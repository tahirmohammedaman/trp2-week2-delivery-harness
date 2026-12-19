"""Front door dispatch: Factory contract v1 tools on top of any transport.

Transport-neutral: the relay calls handle_item(item); an HTTPS transport (Friday's sandbox
image) will map a signed tools/call onto the same functions.
"""

from __future__ import annotations

import asyncio
import json
import os
import logging
import re
import time

from ..config import redact, settings
from ..store import dumps, now_ms, save_run_secrets, store

log = logging.getLogger("dispatch")


class FrontDoor:
    def __init__(self, orders, traffic):
        self.orders = orders
        self.traffic = traffic
        self._msg_locks: dict[str, asyncio.Lock] = {}

    # ---- transport entry ------------------------------------------------------
    async def handle_item(self, item: dict) -> tuple[str, dict]:
        mid = item["message_id"]
        lock = self._msg_locks.setdefault(mid, asyncio.Lock())
        async with lock:
            prev = store.one("SELECT output, error FROM relay_items WHERE message_id=?", (mid,))
            if prev and (prev["output"] or prev["error"]):
                # same message offered again: answer exactly as before, act on nothing
                if prev["output"]:
                    return "output", json.loads(prev["output"])
                return "error", json.loads(prev["error"])
            store.execute(
                "INSERT OR IGNORE INTO relay_items(message_id, kind, tool, run_id, received_ms, deadline_ms, delivery, args)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (mid, item.get("kind"), item.get("tool"), item.get("run_id"), now_ms(), item.get("deadline_ms"),
                 item.get("delivery"), dumps(item.get("args"))),
            )
            kind, body = await self._route(item)
            col = "output" if kind == "output" else "error"
            # describe/health answers are not cached across messages, but are per message
            store.execute(f"UPDATE relay_items SET {col}=?, replied_ms=? WHERE message_id=?",
                          (json.dumps(body, default=str), now_ms(), mid))
            return kind, body

    async def _route(self, item: dict) -> tuple[str, dict]:
        kind = item.get("kind")
        tool = item.get("tool")
        args = item.get("args") or {}
        if kind == "health" or tool == "describe":
            return "output", self.describe()
        if kind == "probe":
            return "output", {"ok": True, **self.describe()}
        if kind == "webhook":
            return "output", await self.traffic.on_webhook(item)
        if kind == "call":
            if tool == "submit_order":
                return await self.submit_order(args, item)
            if tool == "order_status":
                return await self.order_status(args)
            if tool == "deliver":
                return "output", await self.traffic.deliver(item.get("run_id") or args.get("run_id"), args,
                                                            item.get("deadline_ms"))
            return "error", {"code": "unknown_tool", "message": f"unknown tool {tool}"}
        log.warning("unknown relay item kind=%s tool=%s", kind, tool)
        return "error", {"code": "unknown_kind", "message": f"unknown kind {kind}"}

    # ---- tools ---------------------------------------------------------------------
    def describe(self) -> dict:
        return {
            "contract_version": "1",
            "name": settings.harness_name,
            "version": settings.harness_version,
            "harnesses": ["harness-stage-loop", "builder-agent-podman"],
            "models": ["claude-opus-5-5 via Claude CLI (planner, builder, reader, change)", "gpt-6.3-astra via Codex CLI (examiner, fallback)"],
        }

    async def submit_order(self, args: dict, item: dict) -> tuple[str, dict]:
        order_id = str(args.get("order_id") or "").strip()
        run_id = str(args.get("run_id") or item.get("run_id") or "").strip()
        kind = args.get("kind") or "new_product"
        if not order_id:
            return "error", {"code": "invalid_input", "message": "order_id required"}
        existing = store.one("SELECT * FROM orders WHERE run_id=? AND order_id=?", (run_id, order_id))
        if existing:
            return "output", _accepted(existing["kind"], existing["product_id"])
        world = args.get("world") or {}
        mcp_url = str(world.get("mcp_url") or "")
        local_ok = os.environ.get("HARNESS_ALLOW_LOCAL_WORLD") == "1" and mcp_url.startswith("http://127.0.0.1")
        world_mode = "live" if (mcp_url.startswith("https://") or local_ok) else "synthetic"
        if kind == "change":
            product_id = str(args.get("product_id") or "") or self.orders.product_for_run(run_id) or ""
        else:
            product_id = make_product_id(args.get("client_name") or "product", run_id)
        if world_mode == "live" and run_id:
            prev = None
            try:
                from ..store import load_run_secrets
                prev = load_run_secrets(run_id)
            except Exception:
                prev = None
            if kind != "change" or not prev:
                save_run_secrets(run_id, world)
        store.execute(
            "INSERT OR IGNORE INTO orders(run_id, order_id, kind, product_id, client_name, request_text, virtual_now,"
            " state, stage, note, release, created_ms, updated_ms, world_mode) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, order_id, kind, product_id, args.get("client_name"), args.get("request_text"),
             args.get("virtual_now"), "queued", "accepted", None, None, now_ms(), now_ms(), world_mode),
        )
        store.event("order.accepted", run_id, order_id=order_id, kind=kind, product_id=product_id,
                    world_mode=world_mode, virtual_now=args.get("virtual_now"),
                    request_text=args.get("request_text"))
        # change orders must gate traffic immediately, before any background work starts
        if kind == "change":
            self.traffic.begin_change(run_id, product_id, order_id, args.get("virtual_now"))
        self.orders.spawn(run_id, order_id, redact(args), world)
        return "output", _accepted(kind, product_id)

    async def order_status(self, args: dict) -> tuple[str, dict]:
        order_id = str(args.get("order_id") or "")
        row = store.one("SELECT * FROM orders WHERE order_id=? ORDER BY created_ms DESC LIMIT 1", (order_id,))
        if not row:
            return "output", {"state": "failed", "note": "unknown order_id"}
        out = {"state": row["state"]}
        if row["stage"]:
            out["stage"] = row["stage"]
        if row["note"]:
            out["note"] = row["note"][:500]
        if row["release"]:
            out["release"] = str(row["release"])
        return "output", out


def _accepted(kind: str, product_id: str) -> dict:
    # Deterministic: a repeated submit_order must get the identical answer.
    return {"accepted": True, "product_id": product_id, "message": f"{kind} order accepted"}


def make_product_id(client_name: str, run_id: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", client_name.lower()).strip("-")[:40] or "product"
    suffix = (run_id or str(int(time.time())))[:8]
    return f"{slug}-{suffix}"
