"""An outage during discovery is not an answer: nothing is stored and the order's outage loop asks again."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from harness import orders, store
from harness.config import settings
from harness.discovery import interview
from harness.stages import common
from harness.world import client as world_client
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


# ---- tool capture: an outage must stop the build, never leave the builder with no tools -----------------


def _world(tmp_path, monkeypatch, factory_side, app_side):
    monkeypatch.setattr(settings, "var_dir", tmp_path)
    w = world_client.World("run-1", {"mcp_url": "https://example.test/mcp", "factory_token": "f", "app_token": "a"})
    w.factory.list_tools = AsyncMock(side_effect=factory_side)
    w.app.list_tools = AsyncMock(side_effect=app_side)
    return w


def test_capture_tools_outage_raises(tmp_path, monkeypatch):
    w = _world(tmp_path, monkeypatch, McpTransportError("HTTP 500", status=500), [[{"name": "x"}]])
    with pytest.raises(McpTransportError):
        asyncio.run(w.capture_tools())


def test_capture_tools_app_refusal_is_kept(tmp_path, monkeypatch):
    w = _world(tmp_path, monkeypatch, [[{"name": "view"}]], McpError("forbidden", "not yet"))
    out = asyncio.run(w.capture_tools())
    assert out["factory"] == [{"name": "view"}] and "error" in out["app"]


def test_capture_tools_empty_factory_list_raises(tmp_path, monkeypatch):
    w = _world(tmp_path, monkeypatch, [[]], [[{"name": "x"}]])
    with pytest.raises(McpTransportError):
        asyncio.run(w.capture_tools())


@pytest.mark.asyncio
async def test_order_waits_for_factory_tools_before_continuing(db, tmp_path, monkeypatch):
    w = _world(tmp_path, monkeypatch, [[], [{"name": "view"}]], [[], []])
    monkeypatch.setattr(orders, "store", db)
    monkeypatch.setenv("WORLD_OUTAGE_WAIT_S", "60")
    sleep = AsyncMock()
    monkeypatch.setattr(orders.asyncio, "sleep", sleep)
    manager = orders.OrderManager(None)
    manager.pipeline = Mock()
    manager.set_state = Mock()
    build = Mock()

    async def discover(order, world):
        tools = await w.capture_tools()
        build(tools["factory"])

    manager.pipeline.run_new_product = discover
    await manager._new_product_through_outages({"run_id": "run-1", "order_id": "o"}, {})
    sleep.assert_awaited_once()
    assert manager.set_state.call_args.args[2:4] == ("discovering", "waiting")
    build.assert_called_once_with([{"name": "view"}])


@pytest.mark.parametrize("before_outage", [[], [{"policy_id": "returns"}]], ids=["policy_list", "policy_read"])
def test_policy_outage_stops_discovery(before_outage):
    w = world([*before_outage, McpTransportError("HTTP 503", status=503)])
    with pytest.raises(McpTransportError):
        asyncio.run(common.read_policies(w, [{"name": "policy_list"}, {"name": "policy_read"}]))


# ---- sibling ids: an entity id no answer carries, formed from a known id -----------------------------------


def test_sibling_ids_from_order_id():
    assert common.sibling_ids("subscription_id", {"LRO-1", "LR-1"}) == ["LRS-1"]
    assert common.sibling_ids("order_id", {"LRO-1"}) == []          # already the order's letter
    assert common.sibling_ids("customer", {"LRO-1"}) == []          # not an <entity>_id argument


def test_sibling_source_names_the_rule():
    src = common.sibling_source({"subscription_id": "LKS-3"}, {"LKO-3", "LK-3"})
    assert src and "LKO-3" in src and "O replaced by S" in src
    assert common.sibling_source({"subscription_id": "LKO-3"}, {"LKO-3"}) is None


def test_observed_shapes_differ():
    a = {"order": {"total": 1, "customer": "c"}}
    b = {"order": {"total": 2, "customer": "d", "lines": [{"item": "x", "price": "1.00"}]}}
    assert common._shape(a) == common._shape({"order": {"customer": "e", "total": 3}})
    assert common._shape(a) != common._shape(b)


def test_live_sibling_probe_finds_subscription():
    async def call_retry(name, args, **kw):
        if args == {"subscription_id": "LRS-1"}:
            return {"ok": True, "data": {"status": "ok", "response": {"subscription": {"id": "LRS-1"}}}}
        return {"ok": True, "data": {"status": "error", "response": {"error": "subscription_unknown"}}}
    w = Mock()
    w.app.call_retry = AsyncMock(side_effect=call_retry)
    tools = [{"name": "orders_get_subscription", "description": "One subscription",
              "inputSchema": {"properties": {"subscription_id": {"type": "string"}}, "required": ["subscription_id"]}}]
    samples = {"orders_get": [{"args": {"order_id": "LRO-1"}, "response": {"order": {"total": 1}}, "observed": True}]}
    found = asyncio.run(common.probe_live_siblings(w, tools, samples))
    assert found == ["orders_get_subscription"]
    got = samples["orders_get_subscription"][0]
    assert got["args"] == {"subscription_id": "LRS-1"} and "LRO-1" in got["id_formed_from"]
