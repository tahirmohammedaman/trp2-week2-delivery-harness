"""Small pure pieces of the harness: change patches, examiner audit, gate runner, discovery dedupe."""

import importlib.util
from pathlib import Path

from harness.build.builder import apply_patch
from harness.discovery.interview import _fresh
from harness.gate.examiner import _disagreement

_spec = importlib.util.spec_from_file_location(
    "runner", Path(__file__).resolve().parents[1] / "src" / "harness" / "gate" / "runner_in_container.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)

SRC = 'def decide(f, r, p):\n    fee = 800\n    credit = f["paid"] - fee\n    return credit\n'


def test_patch_applies_and_keeps_syntax():
    patch = ('<<<<<<< SEARCH\n    credit = f["paid"] - fee\n=======\n    credit = f["paid"] - fee\n'
             '    credit += credit * p["params"].get("bonus_pct", 0) // 100\n>>>>>>> REPLACE')
    out = apply_patch(SRC, patch)
    assert out and "bonus_pct" in out


def test_patch_rejects_unknown_search_and_bad_syntax():
    assert apply_patch(SRC, "<<<<<<< SEARCH\nnot in file\n=======\nx\n>>>>>>> REPLACE") is None
    assert apply_patch(SRC, '<<<<<<< SEARCH\n    fee = 800\n=======\n    fee = (\n>>>>>>> REPLACE') is None
    assert apply_patch(SRC, "no blocks at all") is None


def test_audit_agrees_across_naming_and_nesting():
    exp = {"outcome": "refund", "approval_required": False, "money": {"refund": 3000}}
    assert _disagreement(exp, {"result": {"outcome": "refund", "approval_required": False,
                                          "money": {"payments_refund": 3000}}}) == {}


def test_audit_flags_money_and_outcome_differences():
    exp = {"outcome": "credit", "money": {"credit": 14200}}
    d = _disagreement(exp, {"outcome": "refund", "money": {"refund": 14200}})
    assert "outcome" in d and "money.credit" in d
    assert _disagreement(exp, None) == {"missing": "auditor gave no result"}


def test_runner_normalises_action_types():
    assert runner.norm("payments_refund") == runner.norm("Refund") == "refund"
    assert runner.norm("helpdesk_set_status") == "set_status"


def test_followups_skip_repeats_and_stock_answer_people():
    rows = [{"persona_id": "sam", "question": "For a $150 ticket show the calculation", "answer": "Refund it."}] * 4
    qs = [{"persona_id": "sam", "question": "Something new"},
          {"persona_id": "ivy", "question": "For a $150 ticket, show the calculation steps"},
          {"persona_id": "ivy", "question": "Which statuses exist?"}]
    assert _fresh(qs, rows) == [{"persona_id": "ivy", "question": "Which statuses exist?"}]


def test_extract_file_formats():
    from harness.build.builder import extract_file
    body = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(True)\n"
    assert extract_file(f"=== FILE: tests/test_decide.py ===\n{body}=== END FILE ===", "tests/test_decide.py")
    assert extract_file("```python\ndef decide(f, r, p):\n    return {}\n```", "app/decide.py")
    assert extract_file("def helper():\n    pass\n", "app/decide.py") is None  # no decide() in it


def test_world_envelopes_unwrapped():
    from harness.kit.runtime.context import _unwrap
    inner = {"text": "hi", "ticket": {"id": "TK-1", "status": "open"}}
    real = {"ok": True, "data": {"status": "ok", "replayed": False, "response": inner, "tool": "helpdesk_get_ticket"},
            "error": None, "grade": None}
    assert _unwrap(real) == inner
    assert _unwrap({"ok": True, "data": inner}) == inner
    assert _unwrap(inner) == inner
    assert _unwrap({"status": "open", "text": "x"}) == {"status": "open", "text": "x"}


def test_rule_gap_round_asks_unstated_rules(monkeypatch):
    import asyncio
    from harness.discovery import interview as iv

    class F:
        async def call_retry(self, tool, args):
            q, pid = args["question"], args["persona_id"]
            if "R4" in q and pid == "tomas":
                return {"answer": "R4 Final sale. Final-sale items are not returnable."}
            return {"answer": "Ask me about money."}

    class W:
        factory = F()

    monkeypatch.setattr(iv.store, "execute", lambda *a, **k: None)
    rows = [{"answer": f"R{n} something"} for n in (1, 2, 3, 5)]
    people = [{"id": "rosa"}, {"id": "tomas"}]
    got = asyncio.run(iv._rule_gaps(W(), "run", "o", people, rows, ""))
    asked = [(r["persona_id"], r["rule"]) for r in got]
    assert all(r["rule"] is None for r in got)  # rule-number round off: closing questions only
    assert len(got) == 2
    assert {r["persona_id"] for r in got} == {"rosa", "tomas"}


def test_new_product_order_waits_out_a_world_outage(monkeypatch):
    import asyncio
    from harness import orders as orders_mod
    from harness.world.mcp_http import McpError, McpTransportError

    calls = []

    class P:
        async def run_new_product(self, order, world):
            calls.append(1)
            if len(calls) < 3:
                raise McpTransportError("ReadTimeout")
            return "built"

    o = orders_mod.OrderManager.__new__(orders_mod.OrderManager)
    o.pipeline = P()
    monkeypatch.setattr(o, "set_state", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(orders_mod.store, "event", lambda *a, **k: None)

    async def no_sleep(s):
        return None
    monkeypatch.setattr(orders_mod.asyncio, "sleep", no_sleep)
    order = {"run_id": "r", "order_id": "o"}
    assert asyncio.run(o._new_product_through_outages(order, {})) == "built"
    assert len(calls) == 3

    class Refuse(P):
        async def run_new_product(self, order, world):
            raise McpError("invalid_args", "bad product id")
    o.pipeline = Refuse()
    try:
        asyncio.run(o._new_product_through_outages(order, {}))
        raise AssertionError("a refusal must not be retried")
    except McpError:
        pass


def test_gate_catches_refund_that_changes_on_second_call():
    # The first result alone meets the check. Only the repeat exposes this bug.
    amounts = iter([3000, 3001])

    def decide(facts, reading, policy):
        return {"actions": [{"type": "refund", "amount": next(amounts)}]}

    check = {"facts": {}, "expect": {"money": {"refund": 3000}}}
    assert runner.check_one(decide, [{"version": "1"}], check) == (False, "nondeterministic", True)
