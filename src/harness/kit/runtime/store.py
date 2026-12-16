"""Product state (SQLite, WAL). One database per product per run, shared by every version,
so an approval that v1 asked for is completed by v2."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (request_id TEXT PRIMARY KEY, kind TEXT, subject TEXT, virtual_now TEXT,
  answer TEXT, final TEXT, version TEXT, received_ms INTEGER, done_ms INTEGER);
CREATE TABLE IF NOT EXISTS webhooks (webhook_id TEXT PRIMARY KEY, type TEXT, data TEXT, received_ms INTEGER, done_ms INTEGER, version TEXT);
CREATE TABLE IF NOT EXISTS effects (key TEXT PRIMARY KEY, tool TEXT, args TEXT, result TEXT, error TEXT, at_ms INTEGER, version TEXT);
CREATE TABLE IF NOT EXISTS decisions (subject TEXT PRIMARY KEY, decision TEXT, policy_version TEXT, at_ms INTEGER, version TEXT);
CREATE TABLE IF NOT EXISTS readings (subject TEXT PRIMARY KEY, text_hash TEXT, reading TEXT, model TEXT, at_ms INTEGER);
CREATE TABLE IF NOT EXISTS holds (approval_id TEXT PRIMARY KEY, subject TEXT, plan TEXT, state TEXT,
  decision TEXT, created_ms INTEGER, resolved_ms INTEGER, version TEXT);
CREATE TABLE IF NOT EXISTS orphan_events (approval_id TEXT PRIMARY KEY, event TEXT, at_ms INTEGER);
CREATE TABLE IF NOT EXISTS log (id INTEGER PRIMARY KEY AUTOINCREMENT, at_ms INTEGER, version TEXT, kind TEXT, data TEXT);
"""


def now_ms() -> int:
    return int(time.time() * 1000)


class Store:
    def __init__(self, path: str):
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.executescript(SCHEMA)

    def x(self, sql: str, p: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.db.execute(sql, p)

    def one(self, sql: str, p: tuple = ()) -> dict | None:
        with self._lock:
            r = self.db.execute(sql, p).fetchone()
            return dict(r) if r else None

    def all(self, sql: str, p: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, p).fetchall()]

    def log(self, version: str, kind: str, **data: Any) -> None:
        self.x("INSERT INTO log(at_ms, version, kind, data) VALUES (?,?,?,?)",
               (now_ms(), version, kind, json.dumps(data, default=str)[:20000]))
