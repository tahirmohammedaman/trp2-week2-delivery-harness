"""World door: the run's MCP server, seen with the factory token or the app token."""

from __future__ import annotations

import json
from pathlib import Path

from ..config import redact, settings
from .mcp_http import McpHttpClient


def run_dir(run_id: str) -> Path:
    d = settings.var_dir / "runs" / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d


class World:
    def __init__(self, run_id: str, world: dict):
        self.run_id = run_id
        self.world = world
        self.mcp_url = str(world.get("mcp_url") or "")
        self.live = self.mcp_url.startswith("https://")
        self.factory = McpHttpClient(self.mcp_url, world.get("factory_token", ""), timeout_s=60, name="harness-factory")
        self._app: McpHttpClient | None = None

    @property
    def app(self) -> McpHttpClient:
        if self._app is None:
            self._app = McpHttpClient(self.mcp_url, self.world.get("app_token", ""), timeout_s=30, name="harness-app")
        return self._app

    async def capture_tools(self) -> dict:
        """Save tools/list for both tokens (exact schemas; the help page says they win)."""
        out = {}
        for name, client in (("factory", self.factory), ("app", self.app)):
            try:
                tools = await client.list_tools()
                out[name] = tools
            except Exception as e:  # app token may be refused before the shift
                out[name] = {"error": str(e)}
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
