"""Model calls over plain HTTP, JSON out. Providers: Gemini, Groq, OpenRouter (all free tiers).

Keys rotate: PROVIDER_API_KEY_1, _2, ... On a quota or rate error the key is parked for a
cool-down and the next key is tried. Model names fall back along a list on a 404.
Returns the parsed JSON plus usage (tokens) so the caller can write a ledger row.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field

import httpx

DEFAULT_MODELS = {
    "gemini": os.environ.get("HARNESS_GEMINI_MODELS", "gemini-3.5-flash,gemini-3.8-flash,gemini-flash-latest").split(","),
    "gemini-pro": os.environ.get("HARNESS_GEMINI_PRO_MODELS", "gemini-3.8-flash,gemini-3.5-flash,gemini-flash-latest").split(","),
    "groq": os.environ.get("HARNESS_GROQ_MODELS", "openai/gpt-oss-120b,qwen/qwen3.8-27b").split(","),
    "openrouter": os.environ.get("HARNESS_OPENROUTER_MODELS", "meta-llama/llama-3.3-70b-instruct:free,qwen/qwen3-coder:free").split(","),
}
ENV_PREFIX = {"gemini": "GEMINI_API_KEY", "gemini-pro": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY"}


def env_keys(prefix: str) -> list[str]:
    out = []
    for i in range(1, 30):
        v = os.environ.get(f"{prefix}_{i}", "").strip()
        if v and v not in out:
            out.append(v)
    bare = os.environ.get(prefix, "").strip()
    if bare and bare not in out:
        out.append(bare)
    return out


class LlmError(Exception):
    pass


@dataclass
class LlmResult:
    data: dict | list | str
    text: str
    provider: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0


@dataclass
class _KeyState:
    parked_until: dict[str, float] = field(default_factory=dict)
    bad_models: set[str] = field(default_factory=set)


_state: dict[str, _KeyState] = {}


async def complete_json(provider: str, system: str, user: str, *, temperature: float = 0.0, max_tokens: int = 8192,
                        timeout_s: float = 120.0, json_mode: bool = True, models: list[str] | None = None) -> LlmResult:
    """Call `provider` (gemini, gemini-pro, groq, openrouter); rotate keys and models until one answers."""
    keys = env_keys(ENV_PREFIX[provider])
    if not keys:
        raise LlmError(f"no keys for {provider}")
    st = _state.setdefault(provider, _KeyState())
    models = [m.strip() for m in (models or DEFAULT_MODELS[provider]) if m.strip()]
    errors = []
    async with httpx.AsyncClient(timeout=timeout_s) as client:
        for round_ in range(3):
            for model in models:
                if model in st.bad_models:
                    continue
                for key in keys:
                    if st.parked_until.get(key, 0) > time.time():
                        continue
                    t0 = time.time()
                    try:
                        if provider.startswith("gemini"):
                            res = await _gemini(client, key, model, system, user, temperature, max_tokens, json_mode)
                        else:
                            res = await _openai_like(client, provider, key, model, system, user, temperature, max_tokens, json_mode)
                        res.seconds = time.time() - t0
                        return res
                    except _Quota as e:
                        st.parked_until[key] = time.time() + e.retry_s
                        errors.append(f"{model}: quota ({e})")
                    except _NoModel as e:
                        st.bad_models.add(model)
                        errors.append(f"{model}: no such model")
                        break
                    except (httpx.HTTPError, _Transient) as e:
                        errors.append(f"{model}: {type(e).__name__} {str(e)[:120]}")
            if not any(st.parked_until.get(k, 0) > time.time() for k in keys):
                if all(m in st.bad_models for m in models):
                    break
                await asyncio.sleep(2.0)
                continue
            # every key parked: wait for the soonest one
            soonest = min([st.parked_until.get(k, 0) for k in keys] + [time.time() + 30])
            await asyncio.sleep(max(1.0, min(30.0, soonest - time.time())))
    raise LlmError(f"{provider}: all keys/models failed: {errors[-6:]}")


class _Quota(Exception):
    def __init__(self, msg: str, retry_s: float = 60.0):
        super().__init__(msg)
        self.retry_s = retry_s


class _NoModel(Exception):
    pass


class _Transient(Exception):
    pass


def _check(resp: httpx.Response) -> None:
    if resp.status_code == 429 or (resp.status_code == 403 and "quota" in resp.text.lower()):
        m = re.search(r'"retryDelay":\s*"(\d+)s"', resp.text)
        raise _Quota(resp.text[:200], float(m.group(1)) + 1 if m else 60.0)
    if resp.status_code == 404:
        raise _NoModel(resp.text[:200])
    if resp.status_code >= 500:
        raise _Transient(f"HTTP {resp.status_code}")
    if resp.status_code >= 400:
        if "model" in resp.text.lower() and ("not found" in resp.text.lower() or "does not exist" in resp.text.lower()
                                             or "decommission" in resp.text.lower()):
            raise _NoModel(resp.text[:200])
        raise _Transient(f"HTTP {resp.status_code}: {resp.text[:300]}")


async def _gemini(client, key, model, system, user, temperature, max_tokens, json_mode) -> LlmResult:
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
    }
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    if os.environ.get("HARNESS_GEMINI_THINKING"):
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": os.environ["HARNESS_GEMINI_THINKING"]}
    resp = await client.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                             headers={"x-goog-api-key": key, "Content-Type": "application/json"}, json=body)
    _check(resp)
    j = resp.json()
    try:
        text = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
    except (KeyError, IndexError):
        raise _Transient(f"empty candidate: {json.dumps(j)[:200]}")
    if not text.strip():
        raise _Transient(f"no text (finish {j['candidates'][0].get('finishReason')})")
    usage = j.get("usageMetadata", {})
    return LlmResult(data=_parse(text) if json_mode else text, text=text, provider="gemini", model=model,
                     tokens_in=usage.get("promptTokenCount", 0), tokens_out=usage.get("candidatesTokenCount", 0))


async def _openai_like(client, provider, key, model, system, user, temperature, max_tokens, json_mode) -> LlmResult:
    url = {"groq": "https://api.groq.com/openai/v1/chat/completions",
           "openrouter": "https://openrouter.ai/api/v1/chat/completions"}[provider]
    body = {"model": model, "temperature": temperature, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    resp = await client.post(url, headers={"Authorization": f"Bearer {key}"}, json=body)
    _check(resp)
    j = resp.json()
    text = j["choices"][0]["message"].get("content") or ""
    usage = j.get("usage", {})
    return LlmResult(data=_parse(text) if json_mode else text, text=text, provider=provider, model=model,
                     tokens_in=usage.get("prompt_tokens", 0), tokens_out=usage.get("completion_tokens", 0))


def _parse(text: str):
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\n?", "", t)
        t = re.sub(r"\n?```\s*$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
        raise _Transient("model did not return JSON")
