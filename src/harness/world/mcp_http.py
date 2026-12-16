"""Minimal MCP client over Streamable HTTP (JSON-RPC 2.0).

Used for both the Sim Hours relay and the world's MCP door. One session per
(url, token); the session id is reused for every call. Responses may come back
as plain JSON or as a short SSE stream; both are handled.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import random
from dataclasses import dataclass
from typing import Any

import httpx

PROTOCOL_VERSION = "2025-06-18"


class McpError(Exception):
    """A JSON-RPC error, or a tool result with isError set."""

    def __init__(self, code: str, message: str, data: Any = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.data = data


class McpTransportError(Exception):
    """Network failure or an unexpected HTTP status (retryable)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class ToolResult:
    data: Any  # structuredContent, or parsed JSON text, or raw text
    raw: dict


def _parse_tool_result(result: dict) -> ToolResult:
    data: Any = result.get("structuredContent")
    if data is None:
        texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
        text = "\n".join(texts)
        try:
            data = json.loads(text) if text else None
        except json.JSONDecodeError:
            data = text
    if result.get("isError"):
        code = "tool_error"
        msg = ""
        if isinstance(data, dict):
            err = data.get("error", data)
            if isinstance(err, dict):
                code = str(err.get("code", code))
                msg = str(err.get("message", ""))
            else:
                msg = str(err)
        else:
            msg = str(data)
            # Errors often arrive as text like "phase_closed: ..."
            head = msg.split(":", 1)[0].strip()
            if head and " " not in head and len(head) < 60:
                code = head
        raise McpError(code, msg, data)
    return ToolResult(data=data, raw=result)


class McpHttpClient:
    def __init__(self, url: str, token: str, *, timeout_s: float = 30.0, name: str = "harness"):
        self.url = url
        self._token = token
        self._timeout = timeout_s
        self._name = name
        self._session_id: str | None = None
        self._ids = itertools.count(1)
        self._init_lock = asyncio.Lock()
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=10.0))
        self.tools: list[dict] | None = None

    async def close(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if self._session_id:
            h["Mcp-Session-Id"] = self._session_id
        return h

    async def _post(self, body: dict, *, timeout_s: float | None = None) -> dict | None:
        try:
            resp = await self._client.post(
                self.url,
                content=json.dumps(body),
                headers=self._headers(),
                timeout=timeout_s or self._timeout,
            )
        except httpx.HTTPError as e:  # network / timeout
            raise McpTransportError(f"{type(e).__name__}: {e}") from e
        if resp.status_code == 404 and self._session_id:
            # session expired on the server: re-initialise once
            self._session_id = None
            raise McpTransportError("session expired", status=404)
        if resp.status_code >= 400:
            raise McpTransportError(f"HTTP {resp.status_code}: {resp.text[:300]}", status=resp.status_code)
        sid = resp.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
        if "id" not in body:  # notification
            return None
        ctype = resp.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            for msg in _iter_sse_json(resp.text):
                if msg.get("id") == body["id"]:
                    return msg
            raise McpTransportError("no matching response in SSE stream")
        if not resp.content:
            raise McpTransportError("empty response")
        return resp.json()

    async def _ensure_init(self) -> None:
        if self._session_id is not None:
            return
        async with self._init_lock:
            if self._session_id is not None:
                return
            msg = await self._post(
                {
                    "jsonrpc": "2.0",
                    "id": next(self._ids),
                    "method": "initialize",
                    "params": {
                        "protocolVersion": PROTOCOL_VERSION,
                        "capabilities": {},
                        "clientInfo": {"name": self._name, "version": "0.1.0"},
                    },
                }
            )
            if msg and "error" in msg:
                raise McpError(str(msg["error"].get("code")), msg["error"].get("message", ""))
            if self._session_id is None:
                self._session_id = ""  # stateless server: no session header
            await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def request(self, method: str, params: dict | None = None, *, timeout_s: float | None = None) -> dict:
        await self._ensure_init()
        body = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params or {}}
        try:
            msg = await self._post(body, timeout_s=timeout_s)
        except McpTransportError as e:
            if e.status == 404:
                await self._ensure_init()
                msg = await self._post(body, timeout_s=timeout_s)
            else:
                raise
        assert msg is not None
        if "error" in msg:
            err = msg["error"]
            raise McpError(str(err.get("code")), err.get("message", ""), err.get("data"))
        return msg.get("result", {})

    async def list_tools(self) -> list[dict]:
        result = await self.request("tools/list")
        self.tools = result.get("tools", [])
        return self.tools

    async def call(self, tool: str, args: dict | None = None, *, timeout_s: float | None = None) -> Any:
        result = await self.request("tools/call", {"name": tool, "arguments": args or {}}, timeout_s=timeout_s)
        return _parse_tool_result(result).data

    async def call_retry(
        self,
        tool: str,
        args: dict | None = None,
        *,
        attempts: int = 6,
        base_delay_s: float = 0.4,
        max_delay_s: float = 5.0,
        deadline: float | None = None,
        timeout_s: float | None = None,
    ) -> Any:
        """Call with exponential backoff + full jitter on transport errors and 5xx-like tool errors.

        Safe only for reads and for writes that carry an idempotency_key.
        `deadline` is an asyncio loop time after which no new attempt starts.
        """
        loop = asyncio.get_running_loop()
        last: Exception | None = None
        for i in range(attempts):
            try:
                return await self.call(tool, args, timeout_s=timeout_s)
            except McpTransportError as e:
                last = e
            except McpError as e:
                if not _retryable_code(e):
                    raise
                last = e
            delay = random.uniform(0, min(max_delay_s, base_delay_s * (2**i)))
            if deadline is not None and loop.time() + delay >= deadline:
                break
            await asyncio.sleep(delay)
        assert last is not None
        raise last


def _retryable_code(e: McpError) -> bool:
    text = f"{e.code} {e.message}".lower()
    return any(k in text for k in ("503", "unavailable", "timeout", "temporar", "rate", "429", "502", "504", "overload"))


def _iter_sse_json(text: str):
    data_lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif line.strip() == "" and data_lines:
            try:
                yield json.loads("\n".join(data_lines))
            except json.JSONDecodeError:
                pass
            data_lines = []
    if data_lines:
        try:
            yield json.loads("\n".join(data_lines))
        except json.JSONDecodeError:
            pass
