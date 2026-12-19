"""Recovery before a product has acknowledged a delivery."""

import asyncio
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from harness import pipeline, store
from harness.config import settings
from harness.deploy import supervisor
from harness.traffic import router

APP = router.AppVersion("1.0.0", 1234)
DELIVERY = {"request_id": "d", "kind": "ticket.created", "product_id": "p", "payload": {"ticket_id": "T-1"}}


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "var_dir", tmp_path)
    state = store.Store(tmp_path / "test.sqlite")
    monkeypatch.setattr(router, "store", state)
    monkeypatch.setattr(pipeline, "store", state)
    return state


def accepted():
    return httpx.Response(200, request=httpx.Request("POST", APP.base), json={"status": "handled"})


@pytest.mark.asyncio
async def test_failed_local_handoff_is_retried_and_first_answer_is_stable(db, monkeypatch):
    traffic = router.TrafficRouter()
    await traffic.switch_live("r", "p", APP)
    post = AsyncMock(side_effect=[httpx.ConnectError("down"), httpx.ReadTimeout("down"), accepted()])
    monkeypatch.setattr(traffic._http, "post", post)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    first = await traffic.deliver("r", DELIVERY, None)
    assert first["status"] == "deferred"
    await asyncio.gather(*traffic._bg)
    assert db.one("SELECT served_by_version FROM deliveries")["served_by_version"] == APP.version
    assert await traffic.deliver("r", DELIVERY, None) == first
    assert post.await_count == 3
    assert all(c.kwargs["json"]["request_id"] == "d" for c in post.await_args_list)
    await traffic._http.aclose()


@pytest.mark.asyncio
async def test_restart_replays_missing_handoff_after_change_gate(db, monkeypatch):
    db.execute("INSERT INTO orders(run_id, order_id, product_id, world_mode, state, stage, kind) "
               "VALUES ('r', 'change', 'p', 'live', 'queued', 'accepted', 'change'),"
               "('r', 'begun', 'p', 'live', 'building', 'implement', 'new_product'),"
               "('dead', 'old', 'q', 'live', 'queued', 'accepted', 'new_product')")
    store.save_run_secrets("r", {"mcp_url": "https://unused"})
    store.save_run_secrets("dead", {"expires_at": "2000-01-01T00:00:00Z"})
    db.execute("INSERT INTO deliveries(run_id, product_id, request_id, payload, status, served_by_version) "
               """VALUES ('r','p','d','{"ticket_id":"T-1"}','deferred',NULL),
                         ('r','p','other','{}','deferred','1.0.0')""")
    traffic = router.TrafficRouter()
    post = AsyncMock(return_value=accepted())
    monkeypatch.setattr(traffic._http, "post", post)

    async def restore(pipe):
        await pipe.traffic.switch_live("r", "p", APP, restored=True)

    monkeypatch.setattr(supervisor, "restore_live", restore)
    orders = Mock()
    await pipeline.Pipeline(orders, traffic).resume()
    orders.spawn.assert_called_once_with("r", "change", {}, {"mcp_url": "https://unused"})
    await asyncio.sleep(0)
    post.assert_not_awaited()
    await traffic.switch_live("r", "p", router.AppVersion("1.1.0", 2345))
    traffic.end_change("r", "p", "change")
    await asyncio.wait_for(asyncio.gather(*traffic._bg), 1)
    post.assert_awaited_once()
    assert post.await_args.args[0] == "http://127.0.0.1:2345/deliver"
    assert post.await_args.kwargs["json"]["payload"] == DELIVERY["payload"]
    await traffic._http.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["discovery", "waiting"])
async def test_restart_starts_new_product_discovery_again(db, monkeypatch, stage):
    db.execute("INSERT INTO orders(run_id, order_id, product_id, world_mode, state, stage, kind) "
               "VALUES ('r','o','p','live','discovering',?,'new_product')", (stage,))
    world = {"mcp_url": "https://unused"}
    store.save_run_secrets("r", world)
    monkeypatch.setattr(supervisor, "restore_live", AsyncMock())
    orders = Mock()
    await pipeline.Pipeline(orders, Mock()).resume()
    orders.spawn.assert_called_once_with("r", "o", {}, world)
