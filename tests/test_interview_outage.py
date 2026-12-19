"""An outage during discovery is not an answer: nothing is stored and the order's outage loop asks again."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from harness import store
from harness.config import settings
from harness.discovery import interview
from harness.world.mcp_http import McpError, McpTransportError


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "var_dir", tmp_path)
    state = store.Store(tmp_path / "test.sqlite")
    monkeypatch.setattr(interview, "store", state)
    return state


QS = [{"persona_id": "p1", "topic": "t", "rule": None, "question": f"q{i}"} for i in range(5)]


def world(side_effect):
    w = Mock()
    w.factory.call_retry = AsyncMock(side_effect=side_effect)
    return w


def test_outage_raises_and_stores_nothing(db):
    w = world(McpTransportError("request timeout"))
    with pytest.raises(McpTransportError):
        asyncio.run(interview._ask_all(w, "run-1", "order-1", QS, start=1))
    assert db.all("SELECT * FROM conversations") == []


def test_server_error_after_retries_is_an_outage(db):
    w = world(McpTransportError("HTTP 500: nginx", status=500))
    with pytest.raises(McpTransportError):
        asyncio.run(interview._ask_all(w, "run-1", "order-1", QS, start=1))
    assert db.all("SELECT * FROM conversations") == []


def test_refusal_is_still_recorded(db):
    w = world(McpError("unknown_persona", "no such person"))
    rows = asyncio.run(interview._ask_all(w, "run-1", "order-1", QS[:2], start=1))
    assert len(rows) == 2 and "no such person" in rows[0]["answer"]
    assert len(db.all("SELECT * FROM conversations")) == 2


def test_answers_are_recorded(db):
    w = world([{"answer": f"a{i}"} for i in range(5)])
    rows = asyncio.run(interview._ask_all(w, "run-1", "order-1", QS, start=1))
    assert sorted(r["answer"] for r in rows) == [f"a{i}" for i in range(5)]
