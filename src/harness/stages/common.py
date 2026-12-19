"""Shared pieces of the stage loop: product repo layout, samples from the practice copy."""

from __future__ import annotations

import json
import logging
import re
import shutil
import time
from pathlib import Path

from ..config import redact, settings
from ..world.mcp_http import McpStopped, retryable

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


def _harvest(obj, ids: set, emails: set) -> None:
    """Ids and emails inside a tool answer, to probe related tools with real values."""
    text = json.dumps(obj, default=str)
    ids.update(re.findall(r"\b[A-Za-z]{1,6}-[A-Za-z0-9]{1,10}\b", text))
    ids.update(re.findall(r"\b[A-Z]{1,6}\d{2,8}\b", text))
    emails.update(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text))
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and (k == "id" or k.endswith("_id") or k in ("customer", "page")) and 0 < len(v) < 60:
                ids.add(v)
            elif isinstance(v, (dict, list)):
                _harvest_ids_only(v, ids)
    elif isinstance(obj, list):
        _harvest_ids_only(obj, ids)


def _harvest_ids_only(obj, ids: set) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and (k == "id" or k.endswith("_id") or k.endswith("_ids")) and 0 < len(v) < 60:
                ids.add(v)
            elif isinstance(v, list) and k.endswith("_ids"):
                ids.update(str(x) for x in v if isinstance(x, (str, int)))
            elif isinstance(v, (dict, list)):
                _harvest_ids_only(v, ids)
    elif isinstance(obj, list):
        for x in obj:
            _harvest_ids_only(x, ids)


def _is_error(res) -> bool:
    if not isinstance(res, dict):
        return False
    if res.get("ok") is False or res.get("isError"):
        return True
    data = res.get("data") if isinstance(res.get("data"), dict) else res
    if isinstance(data, dict) and data.get("status") == "error":
        return True
    inner = data.get("response") if isinstance(data, dict) else None
    return isinstance(inner, dict) and set(inner) == {"error"}


def _rank(arg: str, pool: set) -> list:
    """Candidates for an argument, best guess first: a prefix sharing the argument's first letter
    (ticket_id -> TK-..., order_id -> HO-/O-...), then the rest. Rule ids (R1, R10) last."""
    a = arg.lower()
    def score(v):
        head = re.split(r"[-\d]", v, 1)[0].lower()
        s = 0
        if head and a[:1] in head:
            s -= 2
        if head and head[:1] == a[:1]:
            s -= 1
        if re.fullmatch(r"[A-Z]\d{1,3}", v):  # rule-like ids R1, E10
            s += 5
        return (s, v)
    return sorted(pool, key=score)


_SIBLING = re.compile(r"^([A-Z]{2,5})([A-Z])-(\d{1,8})$")


def sibling_ids(arg: str, ids: set[str]) -> list[str]:
    """Ids of one entity that no answer carries are often a sibling of a known id with one letter changed:
    order LRO-1 -> subscription LRS-1 (Larkspur). For an `<entity>_id` argument, offer each known
    `<prefix><letter>-<n>` id with the letter replaced by the entity's initial."""
    if not arg.endswith("_id") or len(arg) < 4:
        return []
    letter = arg[0].upper()
    out = []
    for i in sorted(ids):
        m = _SIBLING.match(i)
        if m and m.group(2) != letter:
            cand = f"{m.group(1)}{letter}-{m.group(3)}"
            if cand not in ids and cand not in out:
                out.append(cand)
    return out[:6]


def sibling_source(args: dict, ids: set[str]) -> str | None:
    if len(args) != 1:
        return None
    arg, v = next(iter(args.items()))
    if not isinstance(v, str) or v in ids:
        return None
    m = _SIBLING.match(v)
    if not m:
        return None
    for i in sorted(ids):
        n = _SIBLING.match(i)
        if n and n.group(1) == m.group(1) and n.group(3) == m.group(3) and n.group(2) != m.group(2):
            return f"{arg} {v} = id {i} with its letter {n.group(2)} replaced by {m.group(2)}"
    return None


async def probe_samples(w, tools: list[dict], corpus: str, limit_per_tool: int = 2) -> dict:
    """Call read tools on the PRACTICE copy (factory token) with ids found in the interview and in
    earlier answers, to give the builder real response shapes. Writes are never called here. Only
    successful answers count toward the limit; at most one error answer is kept per tool."""
    from ..kit.runtime.context import _unwrap
    # LR-1, TK-104, HO-115, ORD123: dashed ids may have one digit (Larkspur's LR-1); undashed need two (not rule ids)
    ids = set(re.findall(r"\b[A-Z]{1,6}-\d{1,8}\b|\b[A-Z]{1,6}\d{2,8}\b", corpus))
    emails = set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", corpus))
    samples: dict[str, list] = {}
    tried: set = set()
    reads = [t for t in service_tools(tools) if not _is_write(t)]
    # tools without required args (lists) first: their answers seed the id pool
    reads.sort(key=lambda t: len((t.get("inputSchema") or {}).get("required") or []))
    deadline = time.time() + 90
    for _pass in range(2):
        for t in reads:
            got = samples.setdefault(t["name"], [])
            ok_n = sum(1 for g in got if not g.get("error"))
            if ok_n >= limit_per_tool or time.time() > deadline:
                continue
            props = list(((t.get("inputSchema") or {}).get("properties") or {}).keys())
            required = (t.get("inputSchema") or {}).get("required") or props
            if not required:
                cands = [{}]
            elif len(required) == 1:
                arg = required[0]
                pool = emails if ("email" in arg or "customer" in arg) and emails else ids
                if "customer" in arg:
                    pool = pool | {i for i in ids if i.lower().startswith("c")}
                derived = sibling_ids(arg, ids)
                cands = [{arg: v} for v in derived] + \
                    [{arg: v} for v in _rank(arg, pool)[:25] if v not in derived]
            elif set(required) <= {"customer", "days"}:
                cands = [{"customer": v, "days": 90} for v in _rank("customer", emails | ids)[:12]]
            else:
                cands = []
            errs = sum(1 for g in got if g.get("error"))
            for args in cands:
                if ok_n >= limit_per_tool or time.time() > deadline:
                    break
                sig = (t["name"], json.dumps(args, sort_keys=True))
                if sig in tried:
                    continue
                tried.add(sig)
                try:
                    res = await w.factory.call_retry(t["name"], args, timeout_s=15, attempts=2)
                except McpStopped:
                    raise
                except Exception:
                    continue
                if _is_error(res):
                    if errs < 1:
                        got.append({"args": args, "response": redact(_unwrap(res)), "error": True})
                        errs += 1
                    continue
                src = sibling_source(args, ids)  # before harvesting: the answer itself may carry the id
                _harvest(_unwrap(res), ids, emails)
                # the shape app code sees through ctx.read: transport envelopes removed
                sample = {"args": args, "response": redact(_unwrap(res))}
                if src:
                    # the id was in no answer: say how it was formed, the app must form it the same way
                    sample["id_formed_from"] = src
                got.append(sample)
                ok_n += 1
    samples = {k: v for k, v in samples.items() if v}
    log.info("samples: %s", {k: f"{sum(1 for g in v if not g.get('error'))} ok" for k, v in samples.items()})
    return samples


async def probe_live_siblings(w, tools: list[dict], samples: dict, limit_per_tool: int = 2) -> list[str]:
    """Read tools that still have no answer after the practice copy and earlier live traffic (Larkspur's
    practice copy is empty, and no earlier app ever read a subscription): try sibling ids of ids seen in live
    answers, with the app token, reads only. A hit is kept with id_formed_from, so the builder forms the id
    the same way. Returns the tools that got a sample."""
    from ..kit.runtime.context import _unwrap
    ids: set = set()
    emails: set = set()
    for got in samples.values():
        for g in got:
            if not g.get("error"):
                _harvest(g.get("args") or {}, ids, emails)
                _harvest(g.get("response"), ids, emails)
    found = []
    deadline = time.time() + 45
    for t in service_tools(tools):
        name = t.get("name")
        if _is_write(t) or any(not g.get("error") for g in samples.get(name, [])):
            continue
        schema = t.get("inputSchema") or {}
        required = schema.get("required") or list((schema.get("properties") or {}).keys())
        if len(required) != 1:
            continue
        arg, ok = required[0], 0
        for v in sibling_ids(arg, ids):
            if ok >= limit_per_tool or time.time() > deadline:
                break
            try:
                res = await w.app.call_retry(name, {arg: v}, timeout_s=15, attempts=2)
            except McpStopped:
                raise
            except Exception:
                continue
            if _is_error(res):
                continue
            samples.setdefault(name, []).insert(0, {"args": {arg: v}, "response": redact(_unwrap(res)),
                                                    "observed": True, "id_formed_from": sibling_source({arg: v}, ids)})
            ok += 1
        if ok:
            found.append(name)
    return found


def _shape(x, depth: int = 0) -> str:
    """Key signature of an answer (nested two levels): two answers of one tool with different shapes are both
    worth showing (Larkspur: an order with `lines` and prices, and one without)."""
    if isinstance(x, dict):
        if depth >= 2:
            return "{}"
        return "{" + ",".join(f"{k}:{_shape(v, depth + 1)}" for k, v in sorted(x.items())) + "}"
    if isinstance(x, list):
        return "[" + (_shape(x[0], depth + 1) if x else "") + "]"
    return type(x).__name__


def observed_samples(product_id: str, limit_per_tool: int = 3) -> dict:
    """Read answers the real world gave to earlier products of the SAME client (their apps log every
    world call, secrets redacted). Used when the practice copy has no records to probe: it shows the
    builder the true shape of a ticket or an order. Empty for a client never served before."""
    import sqlite3
    from ..kit.runtime.context import _unwrap
    slug = product_id.rsplit("-", 1)[0]
    out: dict[str, list] = {}
    for db_path in sorted(settings.products_dir.glob(f"{slug}-*/state/*.sqlite"), reverse=True):
        if db_path.parent.parent.name == product_id:
            continue
        try:
            db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            rows = db.execute("SELECT data FROM log WHERE kind='world.call' ORDER BY id LIMIT 400").fetchall()
            db.close()
        except sqlite3.Error:
            continue
        for (data,) in rows:
            try:
                x = json.loads(data)
            except ValueError:
                continue
            tool, args = x.get("tool"), x.get("args") or {}
            if not tool or "idempotency_key" in args or _is_error(x.get("result")):
                continue
            got = out.setdefault(tool, [])
            response = redact(_unwrap(x.get("result")))
            shape = _shape(response)
            if len(got) < limit_per_tool and all(_shape(g["response"]) != shape for g in got):
                got.append({"args": args, "response": response, "observed": True})
    return {k: v for k, v in out.items() if v}


async def read_policies(w, tools: list[dict]) -> str:
    names = {t.get("name") for t in tools}
    if "policy_list" not in names:
        return ""
    try:
        lst = await w.factory.call_retry("policy_list", {})
    except McpStopped:
        raise
    except Exception as e:
        if retryable(e):
            raise  # outage: the order waits and reads the policies again
        return ""
    text = [json.dumps(lst, default=str)[:3000]]
    if "policy_read" in names:
        ids = re.findall(r'"(?:policy_id|id|slug|name)":\s*"([^"]+)"', json.dumps(lst))
        arg = next(iter((next(t for t in tools if t["name"] == "policy_read").get("inputSchema") or {})
                        .get("properties", {"policy_id": {}}).keys()), "policy_id")
        for pid in ids[:6]:
            try:
                res = await w.factory.call_retry("policy_read", {arg: pid})
                text.append(json.dumps(res, default=str)[:12000])
            except McpStopped:
                raise
            except Exception as e:
                if retryable(e):
                    raise
                continue
    return "\n\n".join(text)
