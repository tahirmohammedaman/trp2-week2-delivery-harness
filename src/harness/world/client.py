"""World door: the run's MCP server, seen with the factory token or the app token."""

from __future__ import annotations

import json
from pathlib import Path

from ..config import redact, settings
from .mcp_http import Access, McpHttpClient, McpStopped, McpTransportError, retryable


def run_dir(run_id: str) -> Path:
    if not run_id or Path(run_id).name != run_id or run_id == "..":
        raise ValueError("invalid run id")
    d = settings.var_dir / "runs" / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def mark_closed(run_id: str) -> None:
    (run_dir(run_id) / "closed").touch()


def world_access(run_id: str, world: dict, key: str = "app_token") -> Access:
    return Access(world.get(key) or "", run_dir(run_id), world.get("expires_at"))


class World:
    def __init__(self, run_id: str, world: dict):
        self.run_id = run_id
        self.world = world
        self.mcp_url = str(world.get("mcp_url") or "")
        self.live = self.mcp_url.startswith("https://")
        self.factory = McpHttpClient(self.mcp_url, world.get("factory_token", ""), name="harness-factory",
                                     access=world_access(run_id, world, "factory_token"))
        self._app: McpHttpClient | None = None

    @property
    def app(self) -> McpHttpClient:
        if self._app is None:
            self._app = McpHttpClient(self.mcp_url, self.world.get("app_token", ""), name="harness-app",
                                      access=world_access(self.run_id, self.world))
        return self._app

    async def capture_tools(self) -> dict:
        """Save tools/list for both tokens (exact schemas; the help page says they win)."""
        out = {}
        for name, client in (("factory", self.factory), ("app", self.app)):
            try:
                tools = await client.list_tools()
                out[name] = tools
            except McpStopped:
                raise
            except Exception as e:  # app token may be refused before the shift
                if retryable(e):
                    raise  # an outage, not a refusal: the order waits and starts again; never build blind
                out[name] = {"error": str(e)}
        if not (isinstance(out.get("factory"), list) and out["factory"]):
            raise McpTransportError("world listed no factory tools")
        (run_dir(self.run_id) / "tools.json").write_text(json.dumps(redact(out), indent=1))
        return out

    async def view(self) -> dict:
        v = await self.factory.call_retry("view", {})
        (run_dir(self.run_id) / "view.json").write_text(json.dumps(redact(v), indent=1, default=str))
        return v

    async def close(self) -> None:
        await self.factory.close()
        if self._app:
            await self._app.close()
