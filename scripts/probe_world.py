"""Is the Sim Hours world answering? Lists tools with a run's factory token and its app token.

On 18-19 Dec the world answered the factory token but let app-token calls hang (every delivery
then stays deferred). Run this before spending a graded run:

  uv run python scripts/probe_world.py RUN_ID      (a recent run whose secrets the harness stored)
"""

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from harness.world.client import McpHttpClient, world_access  # noqa: E402
from harness.store import load_run_secrets  # noqa: E402


async def main(run_id: str) -> int:
    w = load_run_secrets(run_id) or {}
    if not w.get("mcp_url"):
        print("no stored world for", run_id)
        return 2
    print("expires", w.get("expires_at"))
    bad = 0
    for name in ("factory_token", "app_token"):
        c = McpHttpClient(w["mcp_url"], w.get(name, ""), timeout_s=20, name="probe", access=world_access(run_id, w, name))
        t = time.time()
        try:
            tools = await c.list_tools(attempts=1)
            print(f"{name}: ok in {time.time() - t:.1f}s ({len(tools)} tools)")
        except Exception as e:
            bad += 1
            print(f"{name}: FAIL after {time.time() - t:.1f}s: {type(e).__name__} {str(e)[:120]}")
        await c.close()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1])))
