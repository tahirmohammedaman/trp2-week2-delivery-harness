"""Harness state in SQLite (WAL). One file, shared by every component of the harness process.

Everything written here is redacted first: no tokens or secrets reach the database.
World tokens for an open run live in var/secrets/<run_id>.json (0600, git-ignored) so a
restart can resume pending work.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .config import redact, settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS relay_items (
  message_id TEXT PRIMARY KEY, kind TEXT, tool TEXT, run_id TEXT,
  received_ms INTEGER, deadline_ms INTEGER, delivery INTEGER,
  args TEXT, output TEXT, error TEXT, replied_ms INTEGER, reply_status TEXT
);
CREATE TABLE IF NOT EXISTS orders (
  run_id TEXT NOT NULL, order_id TEXT NOT NULL, kind TEXT, product_id TEXT,
  client_name TEXT, request_text TEXT, virtual_now TEXT,
  state TEXT, stage TEXT, note TEXT, release TEXT,
  created_ms INTEGER, updated_ms INTEGER, world_mode TEXT,
  PRIMARY KEY (run_id, order_id)
);
CREATE TABLE IF NOT EXISTS deliveries (
  run_id TEXT NOT NULL, product_id TEXT NOT NULL, request_id TEXT NOT NULL,
  kind TEXT, virtual_now TEXT, payload TEXT, message_id TEXT,
  status TEXT, served_by_version TEXT, summary TEXT, result TEXT,
  received_ms INTEGER, answered_ms INTEGER, deadline_ms INTEGER, held_ms INTEGER DEFAULT 0,
  PRIMARY KEY (run_id, product_id, request_id)
);
CREATE TABLE IF NOT EXISTS webhooks (
  run_id TEXT, webhook_id TEXT NOT NULL, type TEXT, data TEXT,
  received_ms INTEGER, routed_version TEXT, result TEXT,
  PRIMARY KEY (run_id, webhook_id)
);
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, product_id TEXT, order_id TEXT,
  stage TEXT, harness TEXT, model TEXT, tokens_in INTEGER, tokens_out INTEGER,
  cost_usd REAL, started_ms INTEGER, ended_ms INTEGER, outcome TEXT, commit_sha TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS conversations (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, order_id TEXT, persona_id TEXT,
  topic TEXT, question TEXT, answer TEXT, asked_ms INTEGER
);
CREATE TABLE IF NOT EXISTS releases (
  run_id TEXT, product_id TEXT, version TEXT, order_id TEXT, commit_sha TEXT, port INTEGER,
  state TEXT, created_ms INTEGER, live_ms INTEGER, retired_ms INTEGER, notes TEXT,
  PRIMARY KEY (run_id, product_id, version)
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at_ms INTEGER, run_id TEXT, kind TEXT, data TEXT
);
"""


def now_ms() -> int:
    return int(time.time() * 1000)


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, params)

    def one(self, sql: str, params: tuple | dict = ()) -> dict | None:
        with self._lock:
            row = self._db.execute(sql, params).fetchone()
            return dict(row) if row else None

    def all(self, sql: str, params: tuple | dict = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, params).fetchall()]

    # ---- events / timeline -------------------------------------------------
    def event(self, ev: str, run_id: str | None = None, **data: Any) -> None:
        self.execute(
            "INSERT INTO events(at_ms, run_id, kind, data) VALUES (?,?,?,?)",
            (now_ms(), run_id, ev, json.dumps(redact(data), default=str)),
        )

    # ---- ledger --------------------------------------------------------------
    def ledger(self, **row: Any) -> int:
        cols = ["run_id", "product_id", "order_id", "stage", "harness", "model", "tokens_in", "tokens_out",
                "cost_usd", "started_ms", "ended_ms", "outcome", "commit_sha", "notes"]
        vals = [row.get(c) for c in cols]
        cur = self.execute(f"INSERT INTO ledger({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", tuple(vals))
        return cur.lastrowid


def dumps(obj: Any) -> str:
    return json.dumps(redact(obj), default=str, separators=(",", ":"))


# ---- run secrets (world tokens) -------------------------------------------------
def save_run_secrets(run_id: str, world: dict) -> None:
    d = settings.var_dir / "secrets"
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    p = d / f"{run_id}.json"
    p.write_text(json.dumps(world))
    os.chmod(p, 0o600)


def load_run_secrets(run_id: str) -> dict | None:
    p = settings.var_dir / "secrets" / f"{run_id}.json"
    if p.exists():
        return json.loads(p.read_text())
    return None


store = Store(settings.var_dir / "harness.sqlite")
