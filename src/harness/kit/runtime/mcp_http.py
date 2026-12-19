"""Minimal MCP client over Streamable HTTP (JSON-RPC 2.0).

Used for both the Sim Hours relay and the world's MCP door. One session per
(url, token); the session id is reused for every call. Responses may come back
as plain JSON or as a short SSE stream; both are handled.
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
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
    """Network failure or an unexpected HTTP status."""

    def __init__(self, message: str, status: int | None = None, retry_after: str | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def retry_delay(error: Exception, attempt: int, base: float = 1, cap: float = 30) -> float:
    """Zero-based attempt. Retry-After is a lower bound, even beyond the jittered cap."""
    delay = min(cap, base * 2 ** min(attempt, 10)) * random.uniform(0.8, 1.0)
    header = getattr(error, "retry_after", None)
    if header:
        try:
            wait = int(header) if header.isdecimal() else parsedate_to_datetime(header).timestamp() - time.time()
            return max(delay, float(wait))
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    return delay


class McpStopped(Exception):
    """The run or credential is finished. Never retry or execute a fallback action."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.run_closed = reason == "run closed"


def stop_reason(error: BaseException) -> str | None:
    text = str(error)
    if isinstance(error, McpError) and isinstance(error.data, dict):
        text += f" {error.data.get('code', '')} {error.data.get('message', '')}"
    text = text.lower().replace("_", " ").replace("-", " ")
    if re.search(r"\brun (?:is |has )?(?:closed|diverged|ended)\b", text):
        return "run closed"
    if getattr(error, "status", None) == 401 or str(getattr(error, "code", "")) == "401":
        return "unauthorized"
    # A ticket can contain an expired offer. Only an access failure retires the token.
    if re.search(r"\bexpired\b", text) and "session expired" not in text and (
            isinstance(error, McpTransportError) or str(error.code).lower() == "expired" or
            str(error.message).strip().lower() == "expired" or
            re.search(r"\b(token|credential|authorization|jwt|bearer)\b", text)):
        return "expired"
    return None


class Access:
    """Share run closure and individual token failures across releases and restarts."""

    def __init__(self, token: str, directory: Path | None = None, expires_at: str | None = None,
                 latch: bool = True):
        self.directory = directory
        self.latch = latch  # False: report a dead credential but keep trying (the relay key)
        self.marker = "stopped-" + hashlib.sha256(token.encode()).hexdigest()
        self._stopped = False
        self.expires = None
        if expires_at:
            try:
                dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
                self.expires = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
            except ValueError:
                pass

    @property
    def stopped(self) -> bool:
        if self.directory and not self._stopped:
            self._stopped = (self.directory / "closed").exists() or (self.directory / self.marker).exists()
        return self._stopped or (self.expires is not None and time.time() >= self.expires)

    def check(self) -> None:
        if self.stopped:
            raise McpStopped("run closed or token expired")

    def check_error(self, error: Exception, *, relay_item: bool = False) -> None:
        reason = stop_reason(error)
        if not reason:
            return
        # A late reply can refer to an expired message or a closed run on a healthy relay.
        if relay_item and (reason == "run closed" or
                           (reason == "expired" and re.search("message|item|deadline", str(error), re.I))):
            raise McpStopped(reason) from error
        if not self.latch:
            raise McpStopped(reason) from error
        self._stopped = True
        if self.directory:
            (self.directory / ("closed" if reason == "run closed" else self.marker)).touch()
        raise McpStopped(reason) from error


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
    # Service errors can sit inside a successful MCP result. Inspect only error fields,
    # leaving the original envelopes intact for the caller.
    payload = data
    if isinstance(payload, dict) and payload.get("ok") is True:
        payload = payload.get("data", payload)
    if isinstance(payload, dict) and payload.get("status") == "error":
        payload = payload.get("response", payload)
    envelope_error = isinstance(payload, dict) and (payload.get("ok") is False or payload.get("error"))
    if result.get("isError") or envelope_error:
        code = "tool_error"
        msg = ""
        if isinstance(payload, dict):
            err = payload.get("error") or payload
            if isinstance(err, dict):
                code = str(err.get("code", code))
                msg = str(err.get("message", ""))
            else:
                msg = f"{err} {payload.get('message', '')}".strip()
        else:
            msg = str(payload)
            # Errors often arrive as text like "phase_closed: ..."
            head = msg.split(":", 1)[0].strip()
            if head and " " not in head and len(head) < 60:
                code = head
        error = McpError(code, msg, payload)
        # Preserve ordinary business refusals returned as data for the plan executor.
        if result.get("isError") or stop_reason(error) or retryable(error):
            raise error
    return ToolResult(data=data, raw=result)


class McpHttpClient:
    def __init__(self, url: str, token: str, *, timeout_s: float = 30.0, name: str = "harness",
                 access: Access | None = None):
        self.url = url
        self._token = token
        self.access = access or Access(token)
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
        self.access.check()
        try:
            resp = await self._client.post(
                self.url,
                content=json.dumps(body),
                headers=self._headers(),
                timeout=timeout_s or self._timeout,
            )
        except httpx.HTTPError as e:  # network / timeout
            raise McpTransportError(f"{type(e).__name__}: {e}") from e
        if resp.status_code >= 400:
            raise McpTransportError(f"HTTP {resp.status_code}: {resp.text[:300]}", status=resp.status_code,
                                    retry_after=resp.headers.get("retry-after"))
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
                raise McpError(str(msg["error"].get("code")), msg["error"].get("message", ""), msg["error"].get("data"))
            if self._session_id is None:
                self._session_id = ""  # stateless server: no session header
            await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def request(self, method: str, params: dict | None = None, *, timeout_s: float | None = None) -> dict:
        # Bound the entire attempt, including initialization and any streaming response.
        self.access.check()
        try:
            async with asyncio.timeout(timeout_s or self._timeout):
                return await self._request(method, params, timeout_s)
        except TimeoutError as e:
            raise McpTransportError("request timeout") from e
        except (McpTransportError, McpError) as e:
            self.access.check_error(e, relay_item=(params or {}).get("name") in ("endpoint_reply", "endpoint_inbox_ack"))
            raise

    async def _request(self, method: str, params: dict | None, timeout_s: float | None) -> dict:
        await self._ensure_init()
        body = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params or {}}
        try:
            msg = await self._post(body, timeout_s=timeout_s)
        except McpTransportError as e:
            if e.status == 404 and self._session_id and not stop_reason(e):
                # A stale MCP session can be initialized again with a valid token.
                self._session_id = None
                await self._ensure_init()
                msg = await self._post(body, timeout_s=timeout_s)
            else:
                raise
        assert msg is not None
        if "error" in msg:
            err = msg["error"]
            raise McpError(str(err.get("code")), err.get("message", ""), err.get("data"))
        return msg.get("result", {})

    async def list_tools(self, *, attempts: int = 3) -> list[dict]:
        for attempt in range(attempts):
            try:
                result = await self.request("tools/list")
                break
            except (McpTransportError, McpError) as e:
                if attempt + 1 == attempts or not retryable(e):
                    raise
                await asyncio.sleep(retry_delay(e, attempt))
        self.tools = result.get("tools", [])
        return self.tools

    async def call(self, tool: str, args: dict | None = None, *, timeout_s: float | None = None) -> Any:
        result = await self.request("tools/call", {"name": tool, "arguments": args or {}}, timeout_s=timeout_s)
        try:
            return _parse_tool_result(result).data
        except McpError as e:
            self.access.check_error(e, relay_item=tool in ("endpoint_reply", "endpoint_inbox_ack"))
            raise

    async def call_retry(
        self,
        tool: str,
        args: dict | None = None,
        *,
        attempts: int = 7,
        base_delay_s: float = 1.0,
        max_delay_s: float = 30.0,
        deadline: float | None = None,
        timeout_s: float | None = None,
    ) -> Any:
        """Call with exponential backoff + jitter on transport errors and 5xx-like tool errors.

        Safe only for reads and for writes that carry an idempotency_key.
        `deadline` is an asyncio loop time after which no new attempt starts.
        """
        loop = asyncio.get_running_loop()
        last: Exception | None = None
        for i in range(attempts):
            try:
                return await self.call(tool, args, timeout_s=timeout_s)
            except (McpTransportError, McpError) as e:
                if not retryable(e) or i + 1 == attempts:
                    raise
                last = e
            delay = retry_delay(last, i, base_delay_s, max_delay_s)
            if deadline is not None and loop.time() + delay >= deadline:
                break
            await asyncio.sleep(delay)
        assert last is not None
        raise last


def retryable(e: BaseException) -> bool:
    if not isinstance(e, (McpTransportError, McpError)) or stop_reason(e):
        return False
    if isinstance(e, McpTransportError):
        return e.status is None or e.status in (408, 429) or e.status >= 500
    text = f"{e.code} {e.message}".lower()
    return any(k in text for k in ("503", "timeout", "temporar", "rate limit", "rate_limit", "429", "502",
                                   "504", "overload", "brownout", "service_unavailable")) or bool(
        re.search(r"\bunavailable\b", text))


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
