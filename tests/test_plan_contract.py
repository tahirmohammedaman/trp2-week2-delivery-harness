"""Offline regressions for a truncated interface and silently skipped actions."""

import json
from unittest.mock import AsyncMock, Mock

import pytest

from harness.discovery import mold
from harness.gate import gate, runner_in_container as runner
from harness.stages import new_product

INTERFACE = {
    "facts_schema": {"properties": {"ticket_id": {}}},
    "reading_schema": {"properties": {"intent": {}}},
    "plan_schema": {"properties": {"outcome": {}, "actions": {}}},
    "action_tools": {"respond": {"tool": "helpdesk_reply", "args": {"text": "action.text"}}},
}
TRUNCATED = {"facts_schema": INTERFACE["facts_schema"]}
ORDER = {"run_id": "r", "order_id": "o", "product_id": "shop-r"}


@pytest.mark.asyncio
@pytest.mark.parametrize("strict,second", [(False, None), (True, INTERFACE), (True, TRUNCATED)])
async def test_interface_retry_is_bounded_and_opt_in(monkeypatch, strict, second):
    stage = AsyncMock(side_effect=[Mock(result=Mock(data=x)) for x in (TRUNCATED, second)])
    monkeypatch.setattr(mold, "call_stage", stage)
    plan = mold.make_plan(mold={}, tools=[{"name": "helpdesk_reply"}], runtime_doc="", samples={},
                          order=ORDER, product_id="shop-r", strict_plans=strict)
    if second is TRUNCATED:
        with pytest.raises(RuntimeError, match="reading_schema.*plan_schema.*action_tools"):
            await plan
    else:
        assert await plan == (second or TRUNCATED)
    assert stage.await_count == (2 if strict else 1)
    if strict:
        assert "Missing or invalid" in stage.await_args.args[2]


def test_interface_must_map_to_available_tools():
    assert mold._interface_errors(INTERFACE, [{"name": "another_tool"}])
    tool = {"name": "helpdesk_reply", "inputSchema": {"required": ["text", "idempotency_key"]}}
    assert not mold._interface_errors(INTERFACE, [tool])
    tool["inputSchema"]["required"].append("ticket_id")
    assert "ticket_id" in mold._interface_errors(INTERFACE, [tool])[0]


def test_action_contract_uses_runtime_names_and_allows_intentional_noops():
    types = runner.mapped_types(INTERFACE)

    def category(plan, expect=None, mapped=types):
        return runner.check_one(lambda *_: plan, [{}], {"facts": {}, "expect": expect}, mapped)[1]

    raw = {"actions": [{"tool": "helpdesk_reply", "args": {"text": "hi"}}]}
    assert category(raw, mapped=None) == "ok"
    assert category(raw) == "missing_outcome"
    assert category(dict(raw, outcome="sent")) == "no_executable_action"
    noop = {"outcome": "already_handled", "actions": []}
    assert category(noop, {"money": {"refund": 0}}) == "ok"
    assert category(noop, {"action_types_include": ["respond"]}) == "no_executable_action"
    assert category(noop, {"money": {"refund": 100}}) == "no_executable_action"
    for alias in ("respond", "helpdesk_reply", "reply"):
        assert category({"outcome": "sent", "actions": [{"type": alias}]}) == "ok"
    assert category({"outcome": "sent", "actions": [{"type": "unknown"}]}) == "no_executable_action"


@pytest.mark.asyncio
@pytest.mark.parametrize("broken,total,blocked", [(2, 3, True), (1, 2, False), (0, 0, True)])
async def test_contract_majority_overrides_rate(tmp_path, monkeypatch, broken, total, blocked):
    results = [{"id": i, "rules": [], "pass": i >= broken,
                "category": "missing_outcome" if i < broken else "ok"} for i in range(total)]
    container = AsyncMock(return_value=(0, json.dumps({"results": results}), "offline"))
    monkeypatch.setattr(gate, "run_container", container)
    monkeypatch.setenv("HARNESS_GATE_MIN_RATE", "0")
    verdict = await gate.run_gate(repo=tmp_path, checks_dir=tmp_path, product_id="p", version="1",
                                  run_id="r", evidence=tmp_path / "log", strict_plans=True)
    assert "--strict-plans" in container.await_args.args[1]
    assert verdict["blocked"] is blocked and verdict["pass"] is not blocked
    if broken:
        assert "action_tools" in gate.feedback_for_builder(verdict)


@pytest.mark.asyncio
@pytest.mark.parametrize("usable_first", [False, True])
async def test_waiver_cannot_release_blocked_snapshot(tmp_path, monkeypatch, usable_first):
    monkeypatch.setenv("HARNESS_STRICT_PLANS", "1")
    monkeypatch.setenv("HARNESS_GATE_WAIVER", "1")
    monkeypatch.setattr(new_product, "MAX_GATE_ROUNDS", 2)
    monkeypatch.setattr(new_product.settings, "var_dir", tmp_path)
    monkeypatch.setattr(new_product.settings, "products_dir", tmp_path)
    monkeypatch.setattr(new_product, "GitHubApp", Mock(return_value=Mock(enabled=False)))
    monkeypatch.setattr(new_product, "store", Mock())
    for stage, result in (("interview", []), ("make_mold", {}), ("make_plan", INTERFACE),
                          ("write_checks", None), ("_prepare_repo", None), ("commit_all", "sha")):
        monkeypatch.setattr(new_product, stage, AsyncMock(return_value=result))
    pipe = Mock()
    pipe.world.return_value.capture_tools = AsyncMock(return_value={"factory": []})
    repo = new_product.product_repo("shop-r")

    async def build(gate_feedback, **kwargs):
        (repo / "app").mkdir(exist_ok=True)
        (repo / "app/gather.py").touch()
        (repo / "app/decide.py").write_text("second" if gate_feedback else "first")

    def verdict(passed, blocked):
        return {"pass": False, "passed": passed, "checks": 10, "failed_rules": {}, "blocked": blocked}

    monkeypatch.setattr(new_product, "build", build)
    evaluate = AsyncMock(side_effect=[verdict(1, not usable_first), verdict(3, True)])
    monkeypatch.setattr(new_product, "run_gate", evaluate)
    stage = Mock(side_effect=RuntimeError("stop before deployment"))
    monkeypatch.setattr(new_product.supervisor, "stage_release", stage)
    with pytest.raises(RuntimeError, match="stop before deployment" if usable_first else "no releasable plan"):
        await new_product.run_new_product(pipe, ORDER, {})
    assert new_product.make_plan.await_args.kwargs["strict_plans"]
    assert evaluate.await_args.kwargs["strict_plans"]
    if usable_first:
        assert (repo / "app/decide.py").read_text() == "first"
    else:
        stage.assert_not_called()
        assert not (repo / "release/1.0.0.json").exists()
