"""Deployment: each released version runs as its own process on 127.0.0.1, from its own
release directory (a copy of the product repo at the release commit). The old version keeps
running until the new one is healthy and traffic has switched (blue-green), then it drains
and stops. All versions of a product share one state database per run.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import httpx

from ..config import settings
from ..store import load_run_secrets, now_ms, store
from ..traffic.router import AppVersion

log = logging.getLogger("deploy")
_procs: dict[tuple[str, str, str], subprocess.Popen] = {}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def release_dir(product_id: str, version: str) -> Path:
    return settings.products_dir / product_id / "releases" / version


def state_db(product_id: str, run_id: str) -> Path:
    d = settings.products_dir / product_id / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{run_id[:36]}.sqlite"


def stage_release(repo: Path, product_id: str, version: str) -> Path:
    dst = release_dir(product_id, version)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(repo, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.sqlite*"))
    return dst


async def start_version(*, run_id: str, product_id: str, version: str, world: dict, port: int | None = None,
                        commit_sha: str | None = None, restore: bool = False) -> AppVersion:
    d = release_dir(product_id, version)
    port = port or free_port()
    env = dict(os.environ)
    env.update({
        "PORT": str(port), "PRODUCT_ID": product_id, "PRODUCT_VERSION": version, "RUN_ID": run_id,
        "WORLD_MCP_URL": str(world.get("mcp_url") or ""), "WORLD_TOKEN": str(world.get("app_token") or ""),
        "STATE_DB": str(state_db(product_id, run_id)), "PYTHONPATH": str(d), "PYTHONDONTWRITEBYTECODE": "1",
    })
    _kill_stale(product_id, version)
    logf = open(d / "server.log", "a")
    proc = subprocess.Popen([sys.executable, "-m", "runtime.server"], cwd=str(d), env=env, stdout=logf,
                            stderr=subprocess.STDOUT, start_new_session=True)
    _procs[(run_id, product_id, version)] = proc
    _pidfile(product_id, version).write_text(str(proc.pid))
    app = AppVersion(version=version, port=port, commit_sha=commit_sha)
    ok = await wait_healthy(app, timeout_s=25)
    if not ok:
        proc.terminate()
        raise RuntimeError(f"{product_id} {version} did not become healthy (see {d / 'server.log'})")
    if restore:
        # a restart: the release record (order, created, live times) is history and stays as it was
        store.event("deploy.restored", run_id, product_id=product_id, version=version, port=port, pid=proc.pid)
        return app
    store.execute("INSERT OR REPLACE INTO releases(run_id, product_id, version, order_id, commit_sha, port, state, created_ms)"
                  " VALUES (?,?,?,?,?,?,?,?)", (run_id, product_id, version, None, commit_sha, port, "healthy", now_ms()))
    store.event("deploy.healthy", run_id, product_id=product_id, version=version, port=port, pid=proc.pid)
    return app


async def wait_healthy(app: AppVersion, timeout_s: float) -> bool:
    async with httpx.AsyncClient(timeout=2) as c:
        for _ in range(int(timeout_s * 4)):
            try:
                r = await c.get(f"{app.base}/health")
                if r.status_code == 200 and r.json().get("ok"):
                    return True
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.25)
    return False


async def switch(traffic, *, run_id: str, product_id: str, app: AppVersion, order_id: str | None) -> None:
    prev = traffic.product(run_id, product_id).live
    await traffic.switch_live(run_id, product_id, app)
    store.execute("UPDATE releases SET state='live', live_ms=?, order_id=COALESCE(order_id, ?) WHERE run_id=? AND product_id=? AND version=?",
                  (now_ms(), order_id, run_id, product_id, app.version))
    if prev and prev.version != app.version:
        store.execute("UPDATE releases SET state='retired', retired_ms=? WHERE run_id=? AND product_id=? AND version=?",
                      (now_ms(), run_id, product_id, prev.version))
        asyncio.create_task(_drain_and_stop(run_id, product_id, prev.version))


async def _drain_and_stop(run_id: str, product_id: str, version: str, drain_s: float = 150.0) -> None:
    """Keep the old version up long enough to finish in-flight work (deadline is 120 s)."""
    await asyncio.sleep(drain_s)
    p = _procs.pop((run_id, product_id, version), None)
    if p and p.poll() is None:
        p.terminate()
        store.event("deploy.stopped", run_id, product_id=product_id, version=version)


async def restore_live(pipeline) -> None:
    """After a harness restart: start the live version of each open run again on its port."""
    rows = store.all("SELECT * FROM releases WHERE state='live'")
    for r in rows:
        world = load_run_secrets(r["run_id"])
        if not world:
            continue
        if _expired(world):
            continue  # a closed run: restarting its app would rewrite its release record
        if not release_dir(r["product_id"], r["version"]).exists():
            continue
        try:
            app = await start_version(run_id=r["run_id"], product_id=r["product_id"], version=r["version"], world=world,
                                      port=r["port"], commit_sha=r["commit_sha"], restore=True)
        except Exception as e:
            log.warning("restore %s %s failed: %s", r["product_id"], r["version"], e)
            continue
        await pipeline.traffic.switch_live(r["run_id"], r["product_id"], app, restored=True)
        log.info("restored %s %s on %d", r["product_id"], r["version"], r["port"])


def _expired(world: dict) -> bool:
    from datetime import datetime, timezone
    exp = world.get("expires_at")
    if not exp:
        return False
    try:
        return datetime.fromisoformat(str(exp).replace("Z", "+00:00")) < datetime.now(timezone.utc)
    except ValueError:
        return False


def _pidfile(product_id: str, version: str) -> Path:
    d = settings.var_dir / "pids"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{product_id}-{version}.pid"


def _kill_stale(product_id: str, version: str) -> None:
    """A version left running by an earlier harness process would act beside the new one: stop it."""
    f = _pidfile(product_id, version)
    try:
        pid = int(f.read_text().strip())
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
        if b"runtime.server" in cmd:
            os.kill(pid, signal.SIGTERM)
            log.warning("stopped stale %s %s (pid %d)", product_id, version, pid)
    except (OSError, ValueError):
        pass


def stop_all() -> None:
    for p in _procs.values():
        if p.poll() is None:
            p.terminate()
