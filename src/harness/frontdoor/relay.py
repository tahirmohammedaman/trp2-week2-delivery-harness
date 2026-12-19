"""Relay transport: the harness connects out to Sim Hours and pulls work.

Loop per poller: endpoint_inbox_next -> endpoint_inbox_ack -> handle in the background ->
endpoint_reply. Each poller polls again at once after handing an item off, so a slow
item never blocks the next one. One MCP session is shared by all pollers (max 4 may wait).
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Awaitable, Callable

from ..config import redact, settings
from ..store import now_ms
from ..world.client import mark_closed
from ..world.mcp_http import Access, McpError, McpHttpClient, McpStopped, McpTransportError, retry_delay

log = logging.getLogger("relay")

# handler(item) -> ("output", obj) | ("error", {"code": ..., "message": ...})
Handler = Callable[[dict], Awaitable[tuple[str, dict]]]


class RelayTransport:
    def __init__(self, handler: Handler, *, pollers: int | None = None):
        self.handler = handler
        self.pollers = max(1, min(4, pollers or settings.relay_pollers))
        # The relay key is the front door: a 401 or "expired" during a platform incident must not leave the
        # harness deaf for the rest of the day, so it never latches; pollers back off and keep trying.
        self.client = McpHttpClient(settings.relay_url, settings.relay_key, name="harness-relay",
                                    access=Access(settings.relay_key, latch=False))
        self._stop = asyncio.Event()
        self._inflight: dict[str, asyncio.Task] = {}
        self._raw_log = settings.var_dir / "relay_raw.jsonl"
        self._raw_log.parent.mkdir(parents=True, exist_ok=True)

    async def run(self) -> None:
        log.info("relay: %d pollers -> %s", self.pollers, settings.relay_url)
        tasks = [asyncio.create_task(self._poller(i)) for i in range(self.pollers)]
        await self._stop.wait()
        for t in tasks:
            t.cancel()
        await self.client.close()

    def stop(self) -> None:
        self._stop.set()

    async def _poller(self, idx: int) -> None:
        # stagger so the pollers do not all return at the same instant
        await asyncio.sleep(idx * 0.7)
        failures = 0
        while not self._stop.is_set():
            try:
                res = await self.client.call("endpoint_inbox_next", {"wait_s": 20}, timeout_s=30)
                failures = 0
            except McpStopped as e:
                failures += 1
                log.warning("poller %d: relay refused the key (%s); retry in 30s", idx, e)
                await asyncio.sleep(30.0)
                continue
            except (McpTransportError, McpError) as e:
                delay = retry_delay(e, failures)
                failures += 1
                log.warning("poller %d: inbox_next failed (%s); retry in %.1fs", idx, e, delay)
                await asyncio.sleep(delay)
                continue
            item = (res or {}).get("item") if isinstance(res, dict) else None
            if not item:
                continue
            mid = item.get("message_id")
            if not mid:
                continue
            if mid in self._inflight and not self._inflight[mid].done():
                # re-offer of an item we are still working on: the first task will reply
                continue
            self._inflight[mid] = asyncio.create_task(self._handle(item))

    async def _handle(self, item: dict) -> None:
        mid = item["message_id"]
        self._log_raw(item)
        # Each relay call costs 0.3-2 s. Fast answers (describe, order_status) skip the ack: the
        # reply lands long before the 30 s re-offer. Slow ones ack in parallel with the work.
        fast = item.get("kind") in ("health", "probe") or item.get("tool") in ("describe", "order_status")
        if not fast:
            asyncio.create_task(self._ack(item))
        try:
            kind, body = await self.handler(item)
        except Exception as e:  # never let a handler crash the transport
            log.exception("handler failed for %s", mid)
            kind, body = "error", {"code": "internal_error", "message": str(e)[:400]}
        args = {"message_id": mid}
        if kind == "output":
            args["output"] = body
        else:
            args["error"] = {"code": body.get("code", "internal_error"), "message": str(body.get("message", ""))[:500]}
        for attempt in range(4):
            try:
                r = await self.client.call("endpoint_reply", args, timeout_s=15)
                log.info("reply %s %s/%s -> %s", mid, item.get("kind"), item.get("tool"), (r or {}).get("status"))
                break
            except McpStopped as e:
                self._stopped(item, e)
                break
            except Exception as e:
                log.warning("reply %s failed (attempt %d): %s", mid, attempt + 1, e)
                if attempt < 3:
                    await asyncio.sleep(retry_delay(e, attempt))
        self._inflight.pop(mid, None)

    def _stopped(self, item: dict, error: McpStopped) -> None:
        if error.run_closed:
            run_id = item.get("run_id") or (item.get("args") or {}).get("run_id")
            if run_id:
                mark_closed(run_id)

    async def _ack(self, item: dict) -> None:
        mid = item["message_id"]
        try:
            await self.client.call("endpoint_inbox_ack", {"message_id": mid}, timeout_s=10)
        except McpStopped as e:
            self._stopped(item, e)
        except Exception as e:  # ack failure is harmless if the reply lands in time
            log.warning("ack %s failed: %s", mid, e)

    def _log_raw(self, item: dict) -> None:
        try:
            with self._raw_log.open("a") as f:
                f.write(json.dumps({"at_ms": now_ms(), "item": redact(item)}, default=str) + "\n")
        except OSError:
            pass
