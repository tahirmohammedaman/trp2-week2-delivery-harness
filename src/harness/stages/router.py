"""Stage routing: which coding harness and model runs each stage, and the ledger row it writes.

The table is data so a routing change is one edit with a reason (RESULTS.md records each).
Builder-side stages run on Claude Opus 5.5 first; the examiner runs on a different model family from
whichever family built the product (gpt-6.3-astra), so its checks are a second opinion, not a copy.
The change stage runs while live traffic is held, so it goes to the fastest provider first.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass

from ..kit.runtime.llm import LlmError, LlmResult, available, complete_json, models_for
from ..store import now_ms, store

log = logging.getLogger("router")

ROUTES: dict[str, dict] = {
    # Owner's rule (20 Dec): Claude Opus 5.5 (claude-cli) and gpt-6.3-astra (codex-cli) only.
    # Builder-side stages: Opus first, Astra as the fallback. The examiner runs Astra first, a different
    # family from the Opus builder, so its checks are a second opinion, not a copy (avoid_family enforces it).
    "discover":  {"harness": "harness.discovery", "providers": ["claude-cli", "codex-cli"], "timeout_s": 180},
    "analyse":   {"harness": "harness.mold", "providers": ["claude-cli", "codex-cli"], "timeout_s": 420},
    "plan":      {"harness": "harness.plan", "providers": ["claude-cli", "codex-cli"], "timeout_s": 420},
    "implement": {"harness": "builder-agent (podman sandbox)", "providers": ["claude-cli", "codex-cli"], "timeout_s": 600},
    "implement_core": {"harness": "builder-agent (podman sandbox)", "providers": ["claude-cli", "codex-cli"], "timeout_s": 600},
    "examine":   {"harness": "examiner", "providers": ["codex-cli", "claude-cli"], "timeout_s": 300},
    "audit":     {"harness": "harness.examiner (audit)", "providers": ["codex-cli", "claude-cli"], "timeout_s": 300},
    # latency-critical while traffic is held: Opus at low effort
    "change":    {"harness": "harness.change", "providers": ["claude-cli", "codex-cli"], "timeout_s": 45},
    "change_patch": {"harness": "builder-agent (patch)", "providers": ["claude-cli", "codex-cli"], "timeout_s": 60},
}

# Free tiers: cost is $0 per call; the ledger still records tokens so cost can be priced later.
PRICE_PER_MTOK: dict[str, tuple[float, float]] = {}


def family(model: str) -> str:
    m = model.lower()
    for key, fam in (("gemini", "google"), ("gemma", "google"), ("gpt-oss", "openai"), ("gpt", "openai"),
                     ("o3", "openai"), ("o4", "openai"), ("qwen", "alibaba"),
                     ("mistral", "mistral"), ("devstral", "mistral"), ("codestral", "mistral"), ("deepseek", "deepseek"),
                     ("llama", "meta"), ("claude", "anthropic"), ("glm", "zhipu"), ("kimi", "moonshot"),
                     ("grok", "xai"), ("nemotron", "nvidia")):
        if key in m:
            return fam
    return m.split("/")[0]


@dataclass
class StageCall:
    result: LlmResult
    ledger_id: int


async def call_stage(stage: str, system: str, user: str, *, run_id: str | None, product_id: str | None,
                     order_id: str | None = None, max_tokens: int = 16000, temperature: float = 0.1,
                     note: str = "", json_mode: bool = True, avoid_family: str | None = None,
                     deadline: float | None = None) -> StageCall:
    route = ROUTES[stage]
    errors = []
    started = now_ms()
    t0 = time.time()
    patience = float(os.environ.get("HARNESS_STAGE_PATIENCE_S", "1200")) if not stage.startswith("change") else 90.0
    if deadline is not None:
        patience = max(0.0, min(patience, deadline - t0))
    attempt = 0
    while True:
        attempt += 1
        n_before = len(errors)
        res = await _try_chain(route, system, user, max_tokens, temperature, json_mode, avoid_family, errors)
        if res is not None or time.time() - t0 > patience:
            break
        new = errors[n_before:]
        if new and all("refused" in e for e in new):
            break  # every provider refused this prompt: retrying the same prompt cannot help
        log.warning("stage %s: no provider answered (attempt %d); retrying the chain", stage, attempt)
        await asyncio.sleep(min(60.0, 10.0 * attempt))
    if res is not None:
        pin, pout = PRICE_PER_MTOK.get(res.provider, (0.0, 0.0))
        cost = res.cost_usd or (res.tokens_in * pin + res.tokens_out * pout) / 1e6
        lid = store.ledger(run_id=run_id, product_id=product_id, order_id=order_id, stage=stage.split("_")[0], harness=route["harness"],
                           model=f"{res.provider}/{res.model}", tokens_in=res.tokens_in, tokens_out=res.tokens_out,
                           cost_usd=cost, started_ms=started, ended_ms=now_ms(), outcome="ok",
                           notes=(note + (f" (after {attempt} chain attempts)" if attempt > 1 else ""))[:500])
        return StageCall(res, lid)
    store.ledger(run_id=run_id, product_id=product_id, order_id=order_id, stage=stage.split("_")[0], harness=route["harness"],
                 model="none", tokens_in=0, tokens_out=0, cost_usd=0.0, started_ms=started, ended_ms=now_ms(),
                 outcome="error", notes=("; ".join(errors[-4:]))[:500])
    raise RuntimeError(f"stage {stage}: no provider answered ({time.time() - t0:.0f}s): {errors[-4:]}")


def _metered_spent_usd() -> float:
    """Cost of metered (tenx) calls in the ledger over the last 24 h."""
    r = store.one("SELECT COALESCE(SUM(cost_usd), 0) AS c FROM ledger WHERE model LIKE 'tenx%' AND started_ms > ?",
                  (now_ms() - 86_400_000,))
    return float(r["c"] if r else 0.0)


def _metered_ok() -> bool:
    cap = float(os.environ.get("HARNESS_TENX_BUDGET_USD", "10"))
    spent = _metered_spent_usd()
    if spent >= cap:
        log.warning("metered key: $%.2f spent in 24 h, cap $%.2f: using free tiers only", spent, cap)
        return False
    return True


async def _try_chain(route, system, user, max_tokens, temperature, json_mode, avoid_family, errors):
    for provider in route["providers"]:
        if not available(provider):
            continue
        if provider.startswith("tenx") and not _metered_ok():
            continue
        models = [m for m in models_for(provider) if not avoid_family or family(m) != avoid_family]
        if not models:
            continue
        try:
            return await complete_json(provider, system, user, max_tokens=max_tokens, temperature=temperature,
                                       json_mode=json_mode, timeout_s=route["timeout_s"], models=models,
                                       total_budget_s=route["timeout_s"] * 2)
        except LlmError as e:
            errors.append(str(e)[:300])
    return None


def builder_family(run_id: str, product_id: str) -> str | None:
    row = store.one("SELECT model FROM ledger WHERE run_id=? AND product_id=? AND stage='implement' AND outcome='ok'"
                    " ORDER BY id DESC LIMIT 1", (run_id, product_id))
    return family(row["model"].split("/", 1)[-1]) if row else None
