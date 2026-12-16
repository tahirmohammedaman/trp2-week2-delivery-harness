"""Stage routing: which coding harness and model runs each stage, and the ledger row it writes.

The table is data so a routing change is one edit with a reason (see RESULTS.md).
Builder-side stages (analyse, plan, implement) run on Gemini; the examiner runs on a different
model family (Groq-hosted open models) so its checks are a second opinion, not a copy.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..kit.runtime.llm import LlmResult, complete_json
from ..store import now_ms, store

# stage -> (harness, provider chain); the first provider with a working key answers
ROUTES: dict[str, dict] = {
    "discover":  {"harness": "harness.discovery", "providers": ["gemini", "groq", "openrouter"]},
    # change orders run while traffic is held: a fast model first (Groq ~1 s vs Gemini free ~30 s)
    "analyse":   {"harness": "harness.mold",      "providers": ["gemini-pro", "gemini", "openrouter"]},
    "plan":      {"harness": "harness.plan",      "providers": ["gemini-pro", "gemini", "openrouter"]},
    "implement": {"harness": "builder-agent (podman sandbox)", "providers": ["gemini-pro", "gemini", "openrouter"]},
    "examine":   {"harness": "examiner",          "providers": ["groq", "openrouter"]},
    "change":    {"harness": "harness.change",    "providers": ["groq", "gemini"]},
}

# Free tiers: cost is $0 per call; the ledger still records tokens so cost can be priced later.
PRICE_PER_MTOK = {"gemini": (0.0, 0.0), "groq": (0.0, 0.0), "openrouter": (0.0, 0.0)}


@dataclass
class StageCall:
    result: LlmResult
    ledger_id: int


async def call_stage(stage: str, system: str, user: str, *, run_id: str | None, product_id: str | None,
                     order_id: str | None = None, max_tokens: int = 16000, temperature: float = 0.1,
                     note: str = "", json_mode: bool = True) -> StageCall:
    route = ROUTES[stage]
    errors = []
    started = now_ms()
    t0 = time.time()
    for provider in route["providers"]:
        try:
            res = await complete_json(provider, system, user, max_tokens=max_tokens, temperature=temperature,
                                      json_mode=json_mode, timeout_s=300)
        except Exception as e:  # next provider in the chain
            errors.append(f"{provider}: {e}")
            continue
        pin, pout = PRICE_PER_MTOK.get(res.provider, (0.0, 0.0))
        cost = (res.tokens_in * pin + res.tokens_out * pout) / 1e6
        lid = store.ledger(run_id=run_id, product_id=product_id, order_id=order_id, stage=stage, harness=route["harness"],
                           model=f"{res.provider}/{res.model}", tokens_in=res.tokens_in, tokens_out=res.tokens_out,
                           cost_usd=cost, started_ms=started, ended_ms=now_ms(), outcome="ok", notes=note[:500])
        return StageCall(res, lid)
    store.ledger(run_id=run_id, product_id=product_id, order_id=order_id, stage=stage, harness=route["harness"],
                 model="none", tokens_in=0, tokens_out=0, cost_usd=0.0, started_ms=started, ended_ms=now_ms(),
                 outcome="error", notes=("; ".join(errors))[:500])
    raise RuntimeError(f"stage {stage}: no provider answered ({time.time() - t0:.0f}s): {errors}")
