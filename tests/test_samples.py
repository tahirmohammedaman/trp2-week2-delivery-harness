"""Samples passed to the builder, with simulated world calls and temporary product logs."""

import json
import sqlite3
from unittest.mock import AsyncMock, Mock

import pytest

from harness.config import settings
from harness.stages import common
from harness.world.mcp_http import McpStopped


def tool(name, *required):
    return {"name": name, "inputSchema": {"required": list(required), "properties": {k: {} for k in required}}}


SUBSCRIPTION = tool("get_subscription", "subscription_id")


@pytest.mark.asyncio
async def test_practice_tries_sibling_first_and_explains_it_before_harvesting():
    w = Mock()
    # The list answer seeds the probe. The subscription answer echoes the derived id.
    w.factory.call_retry = AsyncMock(side_effect=[
        {"orders": [{"id": "LRO-01"}]},
        {"ok": True, "data": {"status": "ok", "response": {"id": "LRS-01"}}},
    ])
    samples = await common.probe_samples(w, [SUBSCRIPTION, tool("list_orders")], "", limit_per_tool=1)
    assert [c.args for c in w.factory.call_retry.await_args_list] == [
        ("list_orders", {}), ("get_subscription", {"subscription_id": "LRS-01"}),
    ]
    assert samples["get_subscription"] == [{
        "args": {"subscription_id": "LRS-01"}, "response": {"id": "LRS-01"},
        "id_formed_from": "subscription_id LRS-01 = id LRO-01 with its letter O replaced by S",
    }]
    w.app.call_retry.assert_not_called()


def test_sibling_candidates_are_unique_bounded_and_exclude_known_ids():
    ids = {f"LRO-{i}" for i in range(1, 9)} | {"LRA-2", "LRS-1", "LR-9", "LRO-x"}
    assert common.sibling_ids("subscription_id", ids) == [f"LRS-{i}" for i in range(2, 8)]


def test_observed_samples_keep_three_distinct_shapes_per_tool(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "products_dir", tmp_path)

    def log(product, calls):
        state = tmp_path / product / "state"
        state.mkdir(parents=True)
        db = sqlite3.connect(state / "app.sqlite")
        db.execute("CREATE TABLE log(id INTEGER PRIMARY KEY, kind TEXT, data TEXT)")
        for name, result in calls:
            data = {"tool": name, "args": {}, "result": {"ok": True, "data": result}}
            db.execute("INSERT INTO log(kind, data) VALUES ('world.call', ?)", (json.dumps(data),))
        db.commit()
        db.close()

    bare = {"order": {"id": "LRO-1", "total": 5}}
    priced = {"order": {"id": "LRO-3", "total": 7, "lines": [{"price": 7}]}}
    cancelled = {"order": {"cancelled": True}}
    log("shop-old", [
        ("orders", bare), ("orders", {"order": {"total": 6, "id": "LRO-2"}}),
        ("orders", priced), ("orders", cancelled), ("orders", {"other": 1}), ("lookup", bare),
    ])
    log("shop-current", [("current_only", bare)])
    log("other-old", [("other_client", bare)])
    samples = common.observed_samples("shop-current")
    assert set(samples) == {"orders", "lookup"}
    assert [g["response"] for g in samples["orders"]] == [bare, priced, cancelled]
    assert samples["lookup"] == [{"args": {}, "response": bare, "observed": True}]


@pytest.mark.asyncio
async def test_live_probe_only_fills_missing_reads_and_counts_successes():
    w = Mock()
    w.app.call_retry = AsyncMock(side_effect=[
        {"ok": True, "data": {"status": "error", "response": {"error": "missing"}}},
        {"ok": True, "data": {"status": "ok", "response": {"id": "LRS-2", "token": "secret"}}},
    ])
    write = tool("cancel", "subscription_id")
    write["inputSchema"]["properties"]["idempotency_key"] = {}
    tools = [write, tool("view", "subscription_id"), tool("lookup", "customer_id", "subscription_id"),
             tool("get_order", "order_id"), tool("search", "email"), SUBSCRIPTION]
    miss = {"args": {"order_id": "LRO-0"}, "response": {"id": "LRO-9"}, "error": True}
    samples = {
        "get_order": [{"args": {"ticket_id": "LRT-4"},
                       "response": {"orders": [{"id": "LRO-1"}, {"id": "LRO-2"}, {"id": "LRO-3"}]}}],
        "get_subscription": [miss],
    }
    found = await common.probe_live_siblings(w, tools, samples, limit_per_tool=1)
    assert found == ["get_subscription"]
    assert [c.args for c in w.app.call_retry.await_args_list] == [
        ("get_subscription", {"subscription_id": "LRS-1"}),
        ("get_subscription", {"subscription_id": "LRS-2"}),
    ]
    w.factory.call_retry.assert_not_called()
    hit, original = samples["get_subscription"]
    assert original == miss
    assert hit["observed"] and "LRO-2" in hit["id_formed_from"]
    assert hit["response"] == {"id": "LRS-2", "token": "[REDACTED]"}


@pytest.mark.asyncio
async def test_live_probe_stops_immediately_on_closed_run():
    w = Mock()
    w.app.call_retry = AsyncMock(side_effect=McpStopped("run closed"))
    samples = {"orders": [{"args": {"order_id": "LRO-1"}, "response": {"id": "LRO-2"}}]}
    with pytest.raises(McpStopped):
        await common.probe_live_siblings(w, [SUBSCRIPTION], samples)
    w.app.call_retry.assert_awaited_once()
    assert "get_subscription" not in samples
