"""The runtime's generic plan executor: exactly-once actions, re-delivery, approval first, reject path."""

import asyncio
import importlib
import json
import shutil
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[1] / "src" / "harness" / "kit" / "runtime"

GATHER = '''
async def gather(ctx, delivery):
    await ctx.read("helpdesk_get_ticket", {"ticket_id": delivery["payload"]["ticket_id"]})
    return {"ticket_id": delivery["payload"]["ticket_id"], "ticket_created_at": "2026-12-14T10:00:00Z",
            "order_id": "HT-1", "paid": PAID}
'''
DECIDE = '''
def decide(facts, reading, policy):
    amt = facts["paid"] - 800
    acts = [{"type": "refund", "order_id": facts["order_id"], "line_id": "L1", "amount": amt},
            {"type": "reply", "text": "Refunded."}, {"type": "note", "text": "n1"}, {"type": "note", "text": "n2"},
            {"type": "status", "status": "solved"}]
    return {"outcome": "refund", "actions": acts,
            "approval": {"required": amt > policy["params"]["limit"], "amount": amt, "reason": "over limit"},
            "on_reject": [{"type": "reply", "text": "Sorry."}, {"type": "status", "status": "with_person"}]}
'''
IFACE = {"reading_schema": {"type": "object"}, "action_tools": {
    "payments_refund": {"tool": "payments_refund", "args": {"order_id": "action.order_id", "line_id": "action.line_id",
                                                            "amount": "action.amount"},
                        "key": "ticket:{ticket_id}:refund:{line_id}"},
    "helpdesk_reply": {"tool": "helpdesk_reply", "args": {"ticket_id": "facts.ticket_id", "text": "action.text"},
                       "key": "ticket:{ticket_id}:reply"},
    "note": {"tool": "helpdesk_note", "args": {"ticket_id": "facts.ticket_id", "text": "action.text"},
             "key": "ticket:{ticket_id}:note"},
    "status": {"tool": "helpdesk_set_status", "args": {"ticket_id": "subject", "status": "action.status"},
               "key": "ticket:{ticket_id}:status"}}}


class _Log:
    def log(self, *a, **k):
        pass


class FakeCtx:
    """Mirrors the runtime Ctx surface the glue uses; act/request_approval are at-most-once per key."""

    def __init__(self):
        self.calls, self.keys, self.dec, self.holds = [], {}, {}, {}
        self._texts, self.store, self.version = {}, _Log(), "t"

    async def read(self, tool, args):
        self._texts[args["ticket_id"]] = "please refund"
        return {"text": "please refund"}

    def decision(self, k):
        return self.dec.get(k)

    def save_decision(self, k, d, pv):
        self.dec.setdefault(k, d)
        return self.dec[k]

    async def read_text(self, subject, text, **kw):
        assert text == "please refund"
        return {"intent": "refund", "confidence": 0.9}

    def policy_at(self, when):
        return {"version": "1", "params": {"limit": 25000}}

    async def act(self, tool, args, key):
        if key not in self.keys:
            self.calls.append((tool, args, key))
            self.keys[key] = {"ok": True}
        return self.keys[key]

    async def request_approval(self, *, subject, amount, reason, key, plan, channel=None):
        if key not in self.keys:
            self.calls.append(("approval", amount, key))
            self.keys[key] = "A1"
            self.holds["A1"] = {"approval_id": "A1", "plan": plan}
        return "A1"


@pytest.fixture
def glue(tmp_path, monkeypatch):
    def make(paid: int):
        root = tmp_path / f"rel{paid}"
        (root / "app").mkdir(parents=True)
        (root / "mold").mkdir()
        shutil.copytree(KIT, root / "runtime")
        (root / "app" / "__init__.py").write_text("")
        (root / "app" / "gather.py").write_text(GATHER.replace("PAID", str(paid)))
        (root / "app" / "decide.py").write_text(DECIDE)
        (root / "mold" / "interface.json").write_text(json.dumps(IFACE))
        for m in [m for m in sys.modules if m == "app" or m.startswith(("app.", "runtime"))]:
            del sys.modules[m]
        monkeypatch.syspath_prepend(str(root))
        return importlib.import_module("runtime.glue")
    return make


DELIVERY = {"request_id": "R1", "payload": {"ticket_id": "T-1"}, "virtual_now": "2026-12-15T00:00:00Z"}


def test_actions_once_and_redelivery_reuses_decision(glue):
    g, ctx = glue(18000), FakeCtx()
    asyncio.run(g.handle_delivery(ctx, DELIVERY))
    asyncio.run(g.handle_delivery(ctx, dict(DELIVERY, request_id="R99")))  # re-delivery under a new id
    tools = [c[0] for c in ctx.calls]
    assert tools == ["payments_refund", "helpdesk_reply", "helpdesk_note", "helpdesk_note", "helpdesk_set_status"]
    assert ctx.calls[0][1]["amount"] == 17200
    assert ctx.calls[0][2] == "ticket:T-1:refund:L1"
    assert ctx.calls[3][2] == "ticket:T-1:note:1"  # second note of the same recipe gets its own key


def test_approval_first_then_actions_once(glue):
    g, ctx = glue(30000), FakeCtx()
    out = asyncio.run(g.handle_delivery(ctx, DELIVERY))
    assert "approval requested" in out["summary"]
    assert [c[0] for c in ctx.calls] == ["approval"]  # no money before the decision
    hold = ctx.holds["A1"]
    asyncio.run(g.on_approval(ctx, hold, "approved", {}))
    asyncio.run(g.on_approval(ctx, hold, "approved", {}))  # duplicate decision changes nothing
    assert [c[0] for c in ctx.calls].count("payments_refund") == 1


def test_rejected_runs_on_reject_only(glue):
    g, ctx = glue(30000), FakeCtx()
    asyncio.run(g.handle_delivery(ctx, DELIVERY))
    asyncio.run(g.on_approval(ctx, ctx.holds["A1"], "rejected", {}))
    tools = [c[0] for c in ctx.calls]
    assert "payments_refund" not in tools
    assert tools[1:] == ["helpdesk_reply", "helpdesk_set_status"]


def test_key_recipe_dotted_refs_never_raise():
    from runtime.glue import _key
    facts = {"ticket_id": "T-1", "order": {"id": "HT-1"}}
    a = {"type": "refund", "amount": 100}
    assert _key({"key": "{facts.ticket_id}:{action.type}:{facts.order.id}"}, action=a, facts=facts,
                subject="T-1", idx=0, atype="refund") == "T-1:refund:HT-1"
    assert _key({"key": "{ticket_id}:{type}"}, action=a, facts=facts, subject="T-1", idx=0, atype="refund") == "T-1:refund"
    k = _key({"key": "{nope.x}:{missing}"}, action=a, facts=facts, subject="T-1", idx=2, atype="refund")
    assert k.startswith("T-1")
    assert _key({"key": "refund-{action.amount}"}, action=a, facts=facts, subject="T-1", idx=0,
                atype="refund") == "T-1:refund-100"


def test_opened_at_nested_ticket():
    from runtime.glue import _opened_at
    assert _opened_at({"ticket": {"created_at": "2026-12-14T08:40:00-05:00"}}) == "2026-12-14T08:40:00-05:00"
    assert _opened_at({"opened_at": "2026-12-14T08:00:00Z", "ticket": {"created_at": "x"}}) == "2026-12-14T08:00:00Z"
    assert _opened_at({"ticket": {"opened_at": None}}) is None


def test_money_tools_detected():
    from runtime.glue import _is_money
    assert _is_money("payments_refund") and _is_money("payments_credit")
    assert not _is_money("payments_label") and not _is_money("payments_get_order") and not _is_money("helpdesk_reply")


def test_job_subject_is_stable_across_redelivery():
    from runtime.glue import _subject, is_job
    a = {"request_id": "schedule-1", "kind": "schedule.packing_report", "payload": {"job": "packing_report", "week": "2026-W02"}}
    b = dict(a, request_id="redeliver-7", payload={"job": "packing_report", "week": "2026-W02", "repeat_of": "schedule-1"})
    assert is_job(a) and _subject(a) == _subject(b) == "job:packing_report:job=packing_report:week=2026-W02"
    assert not is_job({"kind": "ticket.created", "payload": {"ticket_id": "LR-1"}})
    assert _subject({"kind": "ticket.created", "payload": {"ticket_id": "LR-1", "order_id": "O1"}}) == "LR-1"


class _OutOfStockCtx(FakeCtx):
    async def act(self, tool, args, key):
        if key not in self.keys:
            self.calls.append((tool, args, key))
            self.keys[key] = {"error": "out_of_stock"} if tool == "payments_replacement" else {"ok": True}
        return self.keys[key]


def test_on_error_fallback_runs_instead_of_rest(glue):
    g = glue(18000)
    g.ACTION_TOOLS["replacement"] = {"tool": "payments_replacement", "args": {"line_id": "action.line_id"},
                                     "key": "ticket:{ticket_id}:replacement:{line_id}"}
    g._decide = lambda facts, reading, policy: {"outcome": "replacement", "actions": [
        {"type": "replacement", "line_id": "L1", "on_error": [
            {"type": "payments_refund", "order_id": "HT-1", "line_id": "L1", "amount": 5000},
            {"type": "helpdesk_reply", "text": "Out of stock, refunded."}]},
        {"type": "helpdesk_reply", "text": "Replacement on its way."}]}
    ctx = _OutOfStockCtx()
    asyncio.run(g.handle_delivery(ctx, DELIVERY))
    asyncio.run(g.handle_delivery(ctx, dict(DELIVERY, request_id="R2")))
    tools = [c[0] for c in ctx.calls]
    assert tools == ["payments_replacement", "payments_refund", "helpdesk_reply"]
    assert ctx.calls[2][1]["text"] == "Out of stock, refunded."


def test_job_skips_reader(glue):
    g = glue(18000)

    class JobCtx(FakeCtx):
        async def read_text(self, *a, **k):
            raise AssertionError("no model read for scheduled work")
    seen = {}
    g._gather = _async_return({"week": "2026-W02"})
    g._decide = lambda f, r, p: seen.setdefault("r", r) and {"outcome": "report", "actions": []}
    asyncio.run(g.handle_delivery(JobCtx(), {"request_id": "s1", "kind": "schedule.packing_report",
                                             "payload": {"job": "packing_report", "week": "2026-W02"}}))
    assert seen["r"]["no_customer_text"] is True


def _async_return(v):
    async def f(ctx, d):
        return v
    return f


def test_world_timeout_is_not_a_refusal(glue):
    """An outage (no answer) must not trigger the on_error fallback: the delivery is re-run later, and the
    replacement is tried again rather than refunded."""
    g = glue(18000)
    from runtime.mcp_http import McpTransportError  # after the fixture: the copy glue imports
    g.ACTION_TOOLS["replacement"] = {"tool": "payments_replacement", "args": {"line_id": "action.line_id"},
                                     "key": "ticket:{ticket_id}:replacement:{line_id}"}
    g._decide = lambda facts, reading, policy: {"outcome": "replacement", "actions": [
        {"type": "replacement", "line_id": "L1", "on_error": [
            {"type": "payments_refund", "order_id": "HT-1", "line_id": "L1", "amount": 5000}]}]}

    class DownCtx(FakeCtx):
        async def act(self, tool, args, key):
            self.calls.append((tool, args, key))
            raise McpTransportError("ReadTimeout")
    ctx = DownCtx()
    with pytest.raises(McpTransportError):
        asyncio.run(g.handle_delivery(ctx, DELIVERY))
    assert [c[0] for c in ctx.calls] == ["payments_replacement"]


@pytest.fixture
def server(glue, monkeypatch):
    root = glue(18000).ROOT
    (root / "policy").mkdir()
    (root / "policy" / "policies.json").write_text('[{"version":"1","params":{"limit":25000}}]')
    (root / "mold" / "mold.json").write_text("{}")
    monkeypatch.setenv("STATE_DB", str(root / "state.sqlite"))
    monkeypatch.setenv("WORLD_MCP_URL", "")
    monkeypatch.setenv("WORLD_RUN_DIR", str(root))
    monkeypatch.setenv("WORLD_EXPIRES_AT", "")
    srv = importlib.import_module("runtime.server")
    srv.ctx.reader = None
    return srv


@pytest.mark.asyncio
async def test_deferred_delivery_finishes_ticket_once_after_outage_and_restart(server, monkeypatch):
    from unittest.mock import AsyncMock
    from runtime.mcp_http import McpTransportError

    calls = []
    offline = True

    async def call(tool, args):
        if offline and tool == "helpdesk_reply":
            raise McpTransportError("timeout")
        calls.append(tool)
        return {"ok": True}

    server.ctx.world = AsyncMock()
    server.ctx.world.call.side_effect = call
    monkeypatch.setattr(server, "RETRY_FOR_S", 0)
    request = AsyncMock()
    request.json.return_value = {**DELIVERY, "kind": "ticket.created"}
    with monkeypatch.context() as patch:
        patch.setattr(asyncio, "sleep", AsyncMock())
        response = await server.deliver(request)
    assert json.loads(response.body)["status"] == "deferred"
    assert calls == ["helpdesk_get_ticket", "payments_refund"]
    assert server.store.one("SELECT final, done_ms FROM requests") == {"final": None, "done_ms": None}

    # Only the database survives a process restart, even after a long outage.
    offline = False
    server.store.x("UPDATE requests SET received_ms=1")
    server.store.db.close()
    server = importlib.reload(server)
    server.ctx.world = AsyncMock()
    server.ctx.world.call.side_effect = call
    resume = asyncio.create_task(server._resume_loop())
    try:
        await asyncio.sleep(0)
        await asyncio.wait_for(server._tasks["R1"], 1)
        assert (await server.deliver(request)).body == response.body
        row = server.store.one("SELECT final, done_ms FROM requests")
        assert json.loads(row["final"])["status"] == "handled" and row["done_ms"]
        assert calls == ["helpdesk_get_ticket", "payments_refund", "helpdesk_reply",
                         "helpdesk_note", "helpdesk_note", "helpdesk_set_status"]
    finally:
        resume.cancel()
        await asyncio.gather(resume, return_exceptions=True)


@pytest.mark.asyncio
async def test_handler_deferral_is_final_and_not_rerun(server, monkeypatch):
    """A deliberate deferral (an approval hold) is finished by the approval path; re-running the delivery
    every resume pass would spend model calls and world reads for nothing."""
    from unittest.mock import AsyncMock

    handler = AsyncMock(side_effect=[{"status": "deferred"}, {"status": "handled"}])
    monkeypatch.setattr(server.handlers, "handle_delivery", handler)
    request = AsyncMock()
    request.json.return_value = DELIVERY
    assert json.loads((await server.deliver(request)).body)["status"] == "deferred"
    assert json.loads(server.store.one("SELECT final FROM requests")["final"])["status"] == "deferred"
    resume = asyncio.create_task(server._resume_loop())
    try:
        await asyncio.sleep(0)
        await server._tasks["R1"]
        assert handler.await_count == 1
    finally:
        resume.cancel()
        await asyncio.gather(resume, return_exceptions=True)


@pytest.mark.asyncio
async def test_dead_token_stops_reconciliation_and_delivery_retries(server, monkeypatch):
    from unittest.mock import AsyncMock
    from runtime.mcp_http import McpStopped

    handler = AsyncMock(side_effect=McpStopped("expired"))
    monkeypatch.setattr(server.handlers, "handle_delivery", handler)
    assert (await server._run_delivery(DELIVERY))["status"] == "rejected"
    handler.assert_awaited_once()
    (server.ROOT / "closed").touch()
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    await server._resume_loop()
    await server._reconcile_loop()
    asyncio.sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_deadline_does_not_cancel_background_ticket_update(server):
    from unittest.mock import AsyncMock

    ready = asyncio.Event()
    calls = []

    async def call(tool, args):
        await ready.wait()
        calls.append(tool)
        return {"ok": True}

    server.ctx.world = AsyncMock()
    server.ctx.world.call.side_effect = call
    request = AsyncMock()
    request.json.return_value = {**DELIVERY, "budget_ms": 1000}
    response = await server.deliver(request)
    assert json.loads(response.body)["status"] == "deferred"
    assert not server._tasks["R1"].done()
    ready.set()
    await asyncio.wait_for(server._tasks["R1"], 1)
    assert calls[-1] == "helpdesk_set_status"
    assert json.loads(server.store.one("SELECT final FROM requests")["final"])["status"] == "handled"
