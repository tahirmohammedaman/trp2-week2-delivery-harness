"""Shared pieces of the stage loop: product repo layout, samples from the practice copy."""

from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path

from ..config import redact, settings

log = logging.getLogger("stages")

KIT = Path(__file__).resolve().parents[1] / "kit"
META_TOOLS = {"view", "ask_person", "mark_build_complete", "report_change_live", "practice_reset"}


def product_repo(product_id: str) -> Path:
    return settings.products_dir / product_id / "repo"


def vendor_runtime(repo: Path) -> None:
    dst = repo / "runtime"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(KIT / "runtime", dst, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(KIT / "RUNTIME.md", repo / "RUNTIME.md")


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, default=str) + "\n")


def service_tools(tools: list[dict]) -> list[dict]:
    return [t for t in tools if t.get("name") not in META_TOOLS]


def _is_write(t: dict) -> bool:
    props = ((t.get("inputSchema") or {}).get("properties") or {})
    return "idempotency_key" in props


async def probe_samples(w, tools: list[dict], corpus: str, limit_per_tool: int = 2) -> dict:
    """Call read tools on the PRACTICE copy (factory token) with ids found in the interview, to
    give the builder real response shapes. Writes are never called here."""
    ids = set(re.findall(r"\b[A-Z]{1,6}-?\d{2,8}\b", corpus))
    emails = set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", corpus))
    samples: dict[str, list] = {}
    for t in service_tools(tools):
        if _is_write(t):
            continue
        props = list(((t.get("inputSchema") or {}).get("properties") or {}).keys())
        required = (t.get("inputSchema") or {}).get("required") or props
        cands: list[dict] = []
        if not required:
            cands = [{}]
        elif len(required) == 1:
            arg = required[0]
            pool = emails if ("email" in arg or "customer" in arg) else ids
            cands = [{arg: v} for v in sorted(pool)[:12]]
        elif set(required) <= {"customer", "days"}:
            cands = [{"customer": v, "days": 90} for v in sorted(emails | ids)[:8]]
        got = []
        for args in cands:
            if len(got) >= limit_per_tool:
                break
            try:
                res = await w.factory.call(t["name"], args, timeout_s=15)
                # the shape app code sees through ctx.read: transport envelopes removed
                from ..kit.runtime.context import _unwrap
                got.append({"args": args, "response": redact(_unwrap(res))})
            except Exception:
                continue
        if got:
            samples[t["name"]] = got
    log.info("samples: %s", {k: len(v) for k, v in samples.items()})
    return samples


async def read_policies(w, tools: list[dict]) -> str:
    names = {t.get("name") for t in tools}
    if "policy_list" not in names:
        return ""
    try:
        lst = await w.factory.call("policy_list", {})
    except Exception:
        return ""
    text = [json.dumps(lst, default=str)[:3000]]
    if "policy_read" in names:
        ids = re.findall(r'"(?:policy_id|id|slug|name)":\s*"([^"]+)"', json.dumps(lst))
        arg = next(iter((next(t for t in tools if t["name"] == "policy_read").get("inputSchema") or {})
                        .get("properties", {"policy_id": {}}).keys()), "policy_id")
        for pid in ids[:6]:
            try:
                res = await w.factory.call("policy_read", {arg: pid})
                text.append(json.dumps(res, default=str)[:12000])
            except Exception:
                continue
    return "\n\n".join(text)
