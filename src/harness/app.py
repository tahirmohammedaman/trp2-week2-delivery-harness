"""Harness process entry point: `uv run harness serve`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from .config import settings


def _setup_logging() -> None:
    settings.var_dir.mkdir(parents=True, exist_ok=True)
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    logging.basicConfig(level=logging.INFO, format=fmt,
                        handlers=[logging.StreamHandler(sys.stdout),
                                  logging.FileHandler(settings.var_dir / "harness.log")])
    logging.getLogger("httpx").setLevel(logging.WARNING)


async def serve() -> None:
    from .frontdoor.dispatch import FrontDoor
    from .frontdoor.relay import RelayTransport
    from .orders import OrderManager
    from .traffic.router import TrafficRouter

    traffic = TrafficRouter()
    orders = OrderManager(traffic)
    try:
        from .pipeline import Pipeline
        orders.pipeline = Pipeline(orders, traffic)
        await orders.pipeline.resume()
    except ImportError as e:  # pipeline not built yet
        logging.getLogger("app").warning("pipeline unavailable: %s", e)
    door = FrontDoor(orders, traffic)
    relay = RelayTransport(door.handle_item)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, relay.stop)
    try:
        await relay.run()
    finally:
        from .deploy import supervisor
        supervisor.stop_all()  # app versions do not outlive the harness (a restart restores them)


def main() -> None:
    ap = argparse.ArgumentParser(prog="harness")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the front door (relay) and the pipeline")
    args = ap.parse_args()
    _setup_logging()
    if args.cmd == "serve":
        if not settings.relay_key:
            sys.exit("SIMHOURS_RELAY_KEY missing in .env")
        asyncio.run(serve())
