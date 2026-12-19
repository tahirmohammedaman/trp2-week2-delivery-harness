"""No external calls. Exercise the two copies of the world client through mocked HTTP."""

import asyncio
from email.utils import formatdate
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from harness.config import settings
from harness.deploy import supervisor
from harness.frontdoor.relay import RelayTransport
from harness.kit.runtime import mcp_http as kit
from harness.kit.runtime.context import Ctx
from harness.kit.runtime.store import Store
from harness.world import mcp_http as mcp
from harness.world.client import World, world_access


def test_client_copies_match():
    assert Path(kit.__file__).read_bytes() == Path(mcp.__file__).read_bytes()


@pytest.fixture
def sleep(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "var_dir", tmp_path)
    monkeypatch.setattr(mcp.random, "uniform", lambda lo, hi: hi)
    fake = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", fake)
    return fake


def result(data):
    return httpx.Response(200, json={"result": {"structuredContent": data}})


def mock_post(client, *responses):
    client._session_id = ""
    client._client.post = AsyncMock(side_effect=responses)
    return client._client.post


@pytest.mark.asyncio
async def test_backoff_and_retry_after(sleep, monkeypatch):
    monkeypatch.setattr(mcp.time, "time", lambda: 1000)
    w = World("r", {"mcp_url": "https://unused"})
    post = mock_post(w.factory, httpx.ReadTimeout("timeout"), httpx.Response(502),
                     httpx.Response(503, headers={"Retry-After": "47"}),
                     httpx.Response(504, headers={"Retry-After": formatdate(1050, usegmt=True)}),
                     httpx.Response(503, headers={"Retry-After": "bad"}), result({"ok": False, "error": "timeout"}),
                     result({"ok": True}))
    assert await w.factory.call_retry("view") == {"ok": True}
    assert [c.args[0] for c in sleep.await_args_list] == [1, 2, 47, 50, 16, 30]
    assert post.call_args.kwargs["timeout"] == w.app._timeout == 30
    await w.close()


@pytest.mark.asyncio
async def test_attempt_timeout_includes_initialize(monkeypatch):
    client = mcp.McpHttpClient("https://unused", "", timeout_s=0.01)
    event = asyncio.Event()

    async def hang(*args, **kwargs):
        await event.wait()

    monkeypatch.setattr(client._client, "post", hang)
    with pytest.raises(mcp.McpTransportError, match="timeout"):
        await asyncio.wait_for(client.call("view"), timeout=1)
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("response,closed", [
    (httpx.Response(401), False),
    (httpx.Response(403, text="token expired"), False),
    (httpx.Response(404, text="run closed"), True),
    (httpx.Response(200, json={"error": {"code": "run_diverged", "message": "unavailable"}}), True),
    (result({"ok": False, "error": {"code": "run_closed"}}), True),
    (httpx.Response(200, json={"result": {"isError": True, "content": [{"type": "text", "text": "expired"}]}}), False),
])
async def test_stop_survives_restart_and_is_scoped_to_token_or_run(response, closed, sleep):
    config = {"mcp_url": "https://unused", "factory_token": "factory", "app_token": "app"}
    w = World("r", config)
    post = mock_post(w.app, response)
    w.app._session_id = "session"
    with pytest.raises(mcp.McpStopped):
        await w.app.call_retry("read")
    with pytest.raises(mcp.McpStopped):
        await w.app.list_tools()
    assert w.factory.access.stopped is closed
    assert world_access("r", config).stopped
    assert not world_access("other", config).stopped
    post.assert_awaited_once()
    sleep.assert_not_awaited()
    await w.close()


@pytest.mark.asyncio
async def test_session_404_can_reinitialize(sleep):
    client = mcp.McpHttpClient("https://unused", "valid")
    mock_post(client, httpx.Response(404, text="session expired"), result({}), httpx.Response(202), result({"ok": True}))
    client._session_id = "stale"
    assert await client.call("view") == {"ok": True}
    await client.close()


@pytest.mark.asyncio
async def test_expired_run_never_starts_or_restores_app(sleep, monkeypatch):
    expired = {"expires_at": "2001-01-01T00:00:00Z"}
    args = dict(run_id="r", product_id="p", version="1")
    with pytest.raises(mcp.McpStopped):
        await supervisor.start_version(**args, world=expired)
    monkeypatch.setattr(supervisor.store, "all", lambda sql: [args])
    monkeypatch.setattr(supervisor, "load_run_secrets", lambda run: expired)
    monkeypatch.setattr(supervisor, "release_dir", lambda *a: pytest.fail("should skip restore"))
    await supervisor.restore_live(None)


@pytest.mark.asyncio
async def test_runtime_retries_then_stops(sleep):
    client = kit.McpHttpClient("https://unused", "token")
    post = mock_post(client, httpx.Response(503, headers={"Retry-After": "42"}), httpx.Response(401))
    ctx = Ctx(store=Store(":memory:"), world=client, run_id="r", product_id="p", version="1", policies=[], mold={})
    with pytest.raises(kit.McpStopped):
        await ctx.act("helpdesk_set_status", {}, key="k")
    sleep.assert_awaited_once_with(42)
    assert post.await_count == 2 and not ctx.done("k")
    await client.close()


@pytest.mark.asyncio
async def test_relay_waits_for_retry_after_and_keeps_polling_after_401(sleep):
    """The relay is the front door: a 401 backs off 30 s but never switches the harness off."""
    relay = RelayTransport(AsyncMock())
    post = mock_post(relay.client, httpx.Response(503, headers={"Retry-After": "8"}), httpx.Response(401),
                     httpx.Response(401))

    async def stop_after_third(*a, **k):
        if post.await_count >= 3:
            relay.stop()
    sleep.side_effect = stop_after_third
    await relay._poller(0)
    assert post.await_count == 3 and not relay.client.access.stopped
    assert [c.args[0] for c in sleep.await_args_list] == [0, 8, 30.0, 30.0]
    await relay.client.close()


@pytest.mark.asyncio
async def test_closed_run_reply_leaves_shared_relay_available(sleep):
    relay = RelayTransport(AsyncMock(return_value=("output", {})))
    post = mock_post(relay.client, result({"error": "run_diverged"}))
    await relay._handle({"message_id": "m", "kind": "health", "run_id": "r"})
    assert world_access("r", {}).stopped and not relay.client.access.stopped
    post.assert_awaited_once()
    await relay.client.close()


@pytest.mark.asyncio
async def test_run_closed_webhook_stops_live_app_access(tmp_path, monkeypatch):
    from harness.traffic import router
    from harness.store import Store as HarnessStore

    monkeypatch.setattr(settings, "var_dir", tmp_path)
    monkeypatch.setattr(router, "store", HarnessStore(tmp_path / "harness.sqlite"))
    traffic = router.TrafficRouter()
    access = world_access("r", {"app_token": "app"})
    await traffic.on_webhook({"message_id": "m", "run_id": "r", "args": {"type": "run.closed"}})
    assert access.stopped
    await traffic._http.aclose()


@pytest.mark.asyncio
async def test_submit_persists_before_background_build(tmp_path, monkeypatch):
    from harness import orders, store
    from harness.frontdoor import dispatch

    monkeypatch.setattr(settings, "var_dir", tmp_path)
    db = store.Store(tmp_path / "harness.sqlite")
    monkeypatch.setattr(dispatch, "store", db)
    monkeypatch.setattr(orders, "store", db)
    manager = orders.OrderManager(None)
    manager.pipeline = AsyncMock()
    door = dispatch.FrontDoor(manager, None)
    args = {"order_id": "o", "run_id": "r", "world": {"mcp_url": "https://unused"}}
    kind, answer = await door.submit_order(args, {})
    assert kind == "output" and answer["accepted"]
    assert db.one("SELECT state FROM orders")["state"] == "queued"
    manager.pipeline.run_new_product.assert_not_awaited()
    await manager._tasks["r", "o"]
    manager.pipeline.run_new_product.assert_awaited_once()


@pytest.mark.asyncio
async def test_nested_service_errors_preserve_business_refusals(sleep):
    def service_error(code):
        return result({"ok": True, "data": {"status": "error", "response": {"error": code}}})

    client = mcp.McpHttpClient("https://unused", "valid")
    post = mock_post(client, service_error("offer_expired"), service_error("stock_unavailable"),
                     service_error("503"), service_error("run_diverged"))
    for code in ("offer_expired", "stock_unavailable"):
        response = await client.call_retry("read")
        assert response["data"]["response"]["error"] == code
    with pytest.raises(mcp.McpStopped):
        await client.call_retry("read")
    sleep.assert_awaited_once_with(1)
    assert client.access.stopped and post.await_count == 4
    await client.close()


def test_business_expiry_text_never_retires_a_token():
    """Only an access failure retires a token; a ticket or policy that mentions expiry is ordinary data."""
    for text in ("the refund window for this run has expired", "delivery deadline expired",
                 "idempotency key expired for message 4", "voucher expired"):
        assert mcp.stop_reason(mcp.McpError("tool_error", text)) is None, text
    assert mcp.stop_reason(mcp.McpError("tool_error", "token expired")) == "expired"
    assert mcp.stop_reason(mcp.McpTransportError("HTTP 401: x", status=401)) == "unauthorized"
