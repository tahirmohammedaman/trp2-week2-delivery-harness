"""A new product starts with the client's history but without a previous build's app."""

from unittest.mock import AsyncMock, Mock

import pytest

from harness.config import settings
from harness.stages import new_product


@pytest.mark.asyncio
async def test_new_product_removes_previous_app_before_build(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "var_dir", tmp_path)
    monkeypatch.setattr(settings, "products_dir", tmp_path)
    pipe = Mock()
    pipe.world.return_value.capture_tools = AsyncMock(return_value={"factory": [{"name": "view"}]})
    monkeypatch.setattr(new_product, "GitHubApp", Mock(return_value=Mock(enabled=False)))
    monkeypatch.setattr(new_product, "store", Mock())
    monkeypatch.setattr(new_product, "commit_all", AsyncMock(return_value="sha"))
    for stage, result in (("interview", []), ("make_mold", {}), ("make_plan", {}), ("write_checks", None)):
        monkeypatch.setattr(new_product, stage, AsyncMock(return_value=result))

    previous = ("app/gather.py", "app/decide.py", "app/handlers.py", "tests/test_decide.py")

    async def prepare(repo, gh, name):
        for path in (*previous, "app/keep.py"):
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text("previous")

    class BuildReached(Exception):
        pass

    async def build(*, repo, **kwargs):
        assert all(not (repo / path).exists() for path in previous)
        assert (repo / "app/keep.py").read_text() == "previous"
        raise BuildReached

    monkeypatch.setattr(new_product, "_prepare_repo", prepare)
    monkeypatch.setattr(new_product, "build", build)
    order = {"run_id": "r", "order_id": "o", "product_id": "shop-r"}
    with pytest.raises(BuildReached):
        await new_product.run_new_product(pipe, order, {})


def test_mold_displays_both_source_and_default_reason():
    from harness.discovery.mold import mold_markdown

    mold = {"params": {"limit": {"value": 0, "unit": "cents", "default": True,
                                 "sources": ["Q01"], "reason": "No amount specified"}}}
    assert "| DEFAULT | Q01 — No amount specified |" in mold_markdown(mold, [])
