"""Model calls, JSON out. Two CLI providers (preferred): claude-cli runs Claude Opus 5.5 through the
Claude Code CLI and codex-cli runs gpt-6.3-astra through the Codex CLI. Both are plain prompt-in,
text-out calls in an empty folder with no tools, so the model sees only the prompt.
HTTP providers (fallback, off by default in routing): Gemini, Groq, Mistral, Cerebras, OpenRouter.

Keys rotate: PROVIDER_API_KEY_1, _2, ... A quota error parks that key for its retry delay; a
503 ("high demand") parks that MODEL for a minute; a request too large for a provider's
per-minute token limit skips the provider at once. Every attempt is logged.
Returns the parsed answer plus usage so the caller can write a ledger row.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field

import httpx

log = logging.getLogger("llm")


def _models(env: str, default: str) -> list[str]:
    return [m.strip() for m in os.environ.get(env, default).split(",") if m.strip()]


DEFAULT_MODELS = {
    "claude-cli": _models("HARNESS_CLAUDE_MODELS", "claude-opus-5-5"),
    "codex-cli": _models("HARNESS_CODEX_MODELS", "gpt-6.3-astra"),
    "gemini": _models("HARNESS_GEMINI_MODELS", "gemini-3.5-flash,gemini-flash-latest,gemini-3.5-flash-lite,gemini-3.8-flash"),
    "gemini-pro": _models("HARNESS_GEMINI_PRO_MODELS", "gemini-3.5-flash,gemini-flash-latest,gemini-3.8-flash,gemini-3.5-flash-lite"),
    "gemini-lite": _models("HARNESS_GEMINI_LITE_MODELS", "gemini-3.5-flash-lite,gemini-flash-lite-latest,gemini-3.1-flash-lite"),
    "groq": _models("HARNESS_GROQ_MODELS", "openai/gpt-oss-120b,qwen/qwen3.8-27b"),
    "mistral": _models("HARNESS_MISTRAL_MODELS", "devstral-medium-latest,mistral-medium-latest,codestral-latest,mistral-small-latest"),
    "cerebras": _models("HARNESS_CEREBRAS_MODELS", "gpt-oss-120b,qwen-3-235b-a22b-instruct-2507"),
    "openrouter": _models("HARNESS_OPENROUTER_MODELS", "openrouter/free,z-ai/glm-5.3:free,nvidia/nemotron-3-ultra-550b-a55b:free,nvidia/nemotron-3.5-super-vl:free"),
    # the cohort's own metered key (10 Academy, OpenAI-compatible); models set per role in .env / routing
    # OpenRouter ids (19 Dec 2026 price list): builder Sonnet 5.5 ($2/$10 per Mtok), fast paths Haiku 5.5 ($0.1/$0.5),
    # examiner a different family from the builder: GPT-6.1 Sol ($2/$10), then DeepSeek V4 Pro
    "tenx": _models("HARNESS_TENX_MODELS", "anthropic/claude-sonnet-5.5,openai/gpt-6.1-sol"),
    "tenx-fast": _models("HARNESS_TENX_FAST_MODELS", "anthropic/claude-haiku-5.5,deepseek/deepseek-v4.1-flash"),
    "tenx-alt": _models("HARNESS_TENX_ALT_MODELS", "openai/gpt-6.1-sol,deepseek/deepseek-v4-pro"),
}
ENV_PREFIX = {"gemini": "GEMINI_API_KEY", "gemini-pro": "GEMINI_API_KEY", "gemini-lite": "GEMINI_API_KEY",
              "groq": "GROQ_API_KEY", "mistral": "MISTRAL_API_KEY", "cerebras": "CEREBRAS_API_KEY",
              "openrouter": "OPENROUTER_API_KEY", "tenx": "TENX_API_KEY", "tenx-fast": "TENX_API_KEY",
              "tenx-alt": "TENX_API_KEY"}
OPENAI_URLS = {"groq": "https://api.groq.com/openai/v1/chat/completions",
               "mistral": "https://api.mistral.ai/v1/chat/completions",
               "cerebras": "https://api.cerebras.ai/v1/chat/completions",
               "openrouter": "https://openrouter.ai/api/v1/chat/completions"}


def _env() -> dict:
    """os.environ, plus a fresh read of the .env file named by HARNESS_DOTENV (keys added while running)."""
    env = dict(os.environ)
    path = os.environ.get("HARNESS_DOTENV")
    if path and os.path.exists(path):
        try:
            for line in open(path):
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    if v.strip():
                        env[k.strip()] = v.strip()
        except OSError:
            pass
    return env


def env_keys(prefix: str) -> list[str]:
    out = []
    environ = _env()
    for i in range(1, 30):
        v = environ.get(f"{prefix}_{i}", "").strip()
        if v and v not in out:
            out.append(v)
    bare = environ.get(prefix, "").strip()
    if bare and bare not in out:
        out.append(bare)
    return out


CLI_PROVIDERS = ("claude-cli", "codex-cli")


def _cli_bin(provider: str) -> str | None:
    env = _env()
    if provider == "claude-cli":
        return env.get("HARNESS_CLAUDE_BIN") or shutil.which("claude")
    return env.get("HARNESS_CODEX_BIN") or shutil.which("codex")


def available(provider: str) -> bool:
    if provider in CLI_PROVIDERS:
        b = _cli_bin(provider)
        return bool(b and os.path.exists(b)) and _env().get("HARNESS_DISABLE_CLI") != "1"
    if provider.startswith("tenx") and not models_for(provider):
        return False
    return bool(env_keys(ENV_PREFIX[provider]))


def models_for(provider: str) -> list[str]:
    """Model list for a provider; tenx lists are re-read from .env so they can be set while running."""
    if provider.startswith("tenx"):
        env = {"tenx": "HARNESS_TENX_MODELS", "tenx-fast": "HARNESS_TENX_FAST_MODELS", "tenx-alt": "HARNESS_TENX_ALT_MODELS"}[provider]
        raw = _env().get(env, "")
        return [m.strip() for m in raw.split(",") if m.strip()] or DEFAULT_MODELS[provider]
    return DEFAULT_MODELS[provider]


def _url(provider: str) -> str:
    if provider.startswith("tenx"):
        base = (_env().get("TENX_BASE_URL") or "https://openrouter.ai/api/v1").rstrip("/")
        return base if base.endswith("/chat/completions") else base + "/chat/completions"
    return OPENAI_URLS[provider]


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
    cost_usd: float = 0.0  # as reported by the provider (0 on free tiers)


# per-task Gemini thinking level (latency-critical paths such as the change set it to "low")
THINKING: contextvars.ContextVar[str | None] = contextvars.ContextVar("gemini_thinking", default=None)


@dataclass
class _State:
    key_parked: dict[str, float] = field(default_factory=dict)
    model_parked: dict[str, float] = field(default_factory=dict)
    bad_models: set[str] = field(default_factory=set)


_state: dict[str, _State] = {}


class _Quota(Exception):
    def __init__(self, msg: str, retry_s: float = 60.0):
        super().__init__(msg)
        self.retry_s = retry_s


class _NoModel(Exception):
    pass


class _Busy(Exception):
    pass


class _TooLarge(Exception):
    pass


class _Transient(Exception):
    pass


class _BadKey(Exception):
    pass


async def complete_json(provider: str, system: str, user: str, *, temperature: float = 0.0, max_tokens: int = 8192,
                        timeout_s: float = 90.0, json_mode: bool = True, models: list[str] | None = None,
                        total_budget_s: float | None = None) -> LlmResult:
    """One provider: rotate its models and keys until one answers, within total_budget_s."""
    if provider in CLI_PROVIDERS:
        return await _cli_complete(provider, system, user, timeout_s=timeout_s, json_mode=json_mode,
                                   models=models or models_for(provider), total_budget_s=total_budget_s)
    keys = env_keys(ENV_PREFIX[provider])
    if not keys:
        raise LlmError(f"no keys for {provider}")
    st = _state.setdefault(provider, _State())
    models = models or models_for(provider)
    deadline = time.time() + (total_budget_s or max(timeout_s * 2.5, 120))
    errors: list[str] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=10)) as client:
        while time.time() < deadline:
            tried = False
            for model in models:
                if model in st.bad_models or st.model_parked.get(model, 0) > time.time():
                    continue
                for key in keys:
                    now = time.time()
                    if st.key_parked.get(key, 0) > now or st.key_parked.get(f"{key}|{model}", 0) > now or now >= deadline:
                        continue
                    tried = True
                    t0 = time.time()
                    try:
                        if provider.startswith("gemini"):
                            res = await _gemini(client, key, model, system, user, temperature, max_tokens, json_mode)
                        else:
                            res = await _openai_like(client, provider, key, model, system, user, temperature, max_tokens, json_mode)
                        res.seconds = time.time() - t0
                        log.info("llm %s/%s ok %.1fs in=%d out=%d", provider, model, res.seconds, res.tokens_in, res.tokens_out)
                        return res
                    except _Quota as e:
                        # rate limits and daily quotas are metered per model: park only this key for this model
                        st.key_parked[f"{key}|{model}"] = time.time() + e.retry_s
                        errors.append(f"{model}: quota")
                    except _Busy:
                        # overload is per request, not per hour: a short pause, then the next model
                        st.model_parked[model] = time.time() + 15
                        errors.append(f"{model}: busy")
                        log.info("llm %s/%s busy (parked 15s)", provider, model)
                        break
                    except _NoModel:
                        st.bad_models.add(model)
                        errors.append(f"{model}: no such model")
                        break
                    except _TooLarge as e:
                        raise LlmError(f"{provider}: request too large ({e})")
                    except _BadKey:
                        st.key_parked[key] = time.time() + 3600  # rejected key: out of rotation (a new key string is a new entry)
                        errors.append(f"{model}: key rejected")
                        log.warning("llm %s: a key was rejected (401/403); taking it out of rotation", provider)
                        continue
                    except (httpx.HTTPError, _Transient) as e:
                        st.key_parked[key] = time.time() + 5  # no tight retry loop on the same key
                        errors.append(f"{model}: {type(e).__name__} {str(e)[:100]}")
                    log.info("llm %s/%s failed after %.1fs: %s", provider, model, time.time() - t0, errors[-1])
            if not tried:
                if all(m in st.bad_models for m in models):
                    break
                waits = [v for v in list(st.key_parked.values()) + list(st.model_parked.values()) if v > time.time()]
                pause = min(waits) - time.time() if waits else 2.0
                if time.time() + pause >= deadline:
                    break
                await asyncio.sleep(max(0.5, min(20.0, pause)))
    raise LlmError(f"{provider}: no answer: {errors[-6:]}")


async def complete_chain(providers: list[str], system: str, user: str, **kw) -> LlmResult:
    errs = []
    for p in providers:
        if not available(p):
            continue
        try:
            return await complete_json(p, system, user, **kw)
        except LlmError as e:
            errs.append(str(e))
    raise LlmError("; ".join(errs) or "no provider configured")


def _check(resp: httpx.Response) -> None:
    t = resp.text.lower()
    if resp.status_code == 413 or "request too large" in t or "context_length" in t or "maximum context" in t:
        raise _TooLarge(resp.text[:160])
    if resp.status_code == 429 or (resp.status_code == 403 and "quota" in t):
        m = re.search(r'"retryDelay":\s*"(\d+)s"', resp.text) or re.search(r"try again in ([\d.]+)s", resp.text)
        raise _Quota(resp.text[:200], float(m.group(1)) + 1 if m else 60.0)
    if resp.status_code == 503 or "high demand" in t or "overloaded" in t:
        raise _Busy(resp.text[:160])
    if resp.status_code == 402 or "need a subscription" in t:
        raise _Quota(resp.text[:160], 120.0)  # account/plan not active yet: retry later, the owner may activate it
    if "not available in your subscription tier" in t or "unavailable for free" in t:
        raise _NoModel(resp.text[:160])
    if resp.status_code in (401, 403) or "invalid api key" in t or "api_key_invalid" in t:
        raise _BadKey(resp.text[:120])
    if resp.status_code == 404:
        raise _NoModel(resp.text[:200])
    if resp.status_code >= 500:
        raise _Transient(f"HTTP {resp.status_code}")
    if resp.status_code >= 400:
        if "model" in t and ("not found" in t or "does not exist" in t or "decommission" in t or "invalid model" in t):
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
    level = THINKING.get() or os.environ.get("HARNESS_GEMINI_THINKING")
    if level and "lite" not in model:
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": level}
    resp = await client.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                             headers={"x-goog-api-key": key, "Content-Type": "application/json"}, json=body)
    _check(resp)
    j = resp.json()
    try:
        cand = j["candidates"][0]
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
    except (KeyError, IndexError):
        raise _Transient(f"empty candidate: {json.dumps(j)[:200]}")
    if not text.strip():
        raise _Transient(f"no text (finish {cand.get('finishReason')})")
    usage = j.get("usageMetadata", {})
    return LlmResult(data=_parse(text) if json_mode else text, text=text, provider="gemini", model=model,
                     tokens_in=usage.get("promptTokenCount", 0),
                     tokens_out=usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0))


async def _openai_like(client, provider, key, model, system, user, temperature, max_tokens, json_mode) -> LlmResult:
    # non-thinking budgets: Gemini's limit counts thinking tokens, these providers' limits do not need to
    body = {"model": model, "temperature": temperature, "max_tokens": min(max_tokens, int(os.environ.get("HARNESS_OAI_MAX_OUT", "16000"))),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if provider.startswith("tenx") or provider == "openrouter":
        body["usage"] = {"include": True}  # OpenRouter reports the call's cost in usage.cost
    resp = await client.post(_url(provider), headers={"Authorization": f"Bearer {key}"}, json=body)
    _check(resp)
    j = resp.json()
    text = (j.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    if not text.strip():
        raise _Transient("empty answer")
    usage = j.get("usage", {})
    return LlmResult(data=_parse(text) if json_mode else text, text=text, provider=provider, model=model,
                     tokens_in=usage.get("prompt_tokens", 0), tokens_out=usage.get("completion_tokens", 0),
                     cost_usd=float(usage.get("cost") or 0.0))


def _parse(text: str):
    t = text.strip()
    t = re.sub(r"^<think>.*?</think>\s*", "", t, flags=re.S)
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


# ---- CLI providers ---------------------------------------------------------------------------------
_CLI_SEM: dict[str, asyncio.Semaphore] = {}
JSON_ONLY = "\n\nReply with the answer only. When JSON is asked for, reply with one JSON value and nothing else."


def _sem(provider: str) -> asyncio.Semaphore:
    if provider not in _CLI_SEM:
        n = int(_env().get("HARNESS_CLI_PARALLEL", "6" if provider == "claude-cli" else "3"))
        _CLI_SEM[provider] = asyncio.Semaphore(n)
    return _CLI_SEM[provider]


async def _run(cmd: list[str], stdin: str, cwd: str, timeout_s: float) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(*cmd, cwd=cwd, stdin=asyncio.subprocess.PIPE,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin.encode()), timeout=timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise _Transient(f"timed out after {timeout_s:.0f}s")
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


async def _cli_once(provider: str, model: str, system: str, user: str, timeout_s: float, json_mode: bool) -> LlmResult:
    binary = _cli_bin(provider)
    effort = THINKING.get()  # "low" on latency-critical paths
    with tempfile.TemporaryDirectory(prefix="llm-cli-") as d:
        t0 = time.time()
        if provider == "claude-cli":
            sp = os.path.join(d, "system.txt")
            with open(sp, "w") as f:
                f.write(system + (JSON_ONLY if json_mode else ""))
            cmd = [binary, "-p", "--model", model, "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                   "--no-session-persistence", "--output-format", "json", "--system-prompt-file", sp]
            if effort in ("low", "medium", "high"):
                cmd += ["--effort", effort]
            code, out, err = await _run(cmd, user, d, timeout_s)
            try:
                j = json.loads(out.strip().splitlines()[-1])
            except (json.JSONDecodeError, IndexError):
                raise _Transient(f"claude exit {code}: {(err or out)[-200:]}")
            if j.get("is_error") or code:
                msg = str(j.get("result") or j.get("subtype") or err)[-200:]
                if "safeguards" in msg or "refus" in msg.lower():
                    # a policy refusal repeats for the same prompt: fail at once so the chain moves on
                    raise LlmError(f"claude-cli refused: {msg[:160]}")
                if "limit" in msg.lower() or "usage" in msg.lower():
                    raise _Quota(msg, 300)
                raise _Transient(f"claude: {msg}")
            text = j.get("result") or ""
            u = j.get("usage") or {}
            tin = int(u.get("input_tokens", 0)) + int(u.get("cache_read_input_tokens", 0)) + int(u.get("cache_creation_input_tokens", 0))
            tout = int(u.get("output_tokens", 0))
            cost = float(j.get("total_cost_usd") or 0.0)
        else:
            op = os.path.join(d, "answer.txt")
            work = os.path.join(d, "work")
            os.mkdir(work)
            prompt = ("You are answering one request as a plain text model. Do not run commands or read files; "
                      "everything you need is below.\n\n=== INSTRUCTIONS ===\n" + system + (JSON_ONLY if json_mode else "")
                      + "\n\n=== REQUEST ===\n" + user)
            cmd = [binary, "exec", "--ignore-user-config", "-m", model, "-c",
                   f'model_reasoning_effort="{effort or "high"}"', "-s", "read-only", "--skip-git-repo-check",
                   "--ephemeral", "-C", work, "-o", op, "-"]
            code, out, err = await _run(cmd, prompt, d, timeout_s)
            text = open(op).read() if os.path.exists(op) else ""
            if code or not text.strip():
                msg = (err or out)[-300:]
                if "usage limit" in msg.lower() or "rate limit" in msg.lower():
                    raise _Quota(msg, 300)
                raise _Transient(f"codex exit {code}: {msg}")
            m = re.search(r"tokens used\s*\n?\s*([\d,]+)", out + err)
            tin, tout, cost = 0, int(m.group(1).replace(",", "")) if m else 0, 0.0
        if not text.strip():
            raise _Transient("empty answer")
        res = LlmResult(data=_parse(text) if json_mode else text, text=text, provider=provider, model=model,
                        tokens_in=tin, tokens_out=tout, cost_usd=cost)
        res.seconds = time.time() - t0
        return res


async def _cli_complete(provider: str, system: str, user: str, *, timeout_s: float, json_mode: bool,
                        models: list[str], total_budget_s: float | None) -> LlmResult:
    if not available(provider):
        raise LlmError(f"{provider}: CLI not available")
    deadline = time.time() + (total_budget_s or max(timeout_s * 2.5, 120))
    errors: list[str] = []
    attempt = 0
    while time.time() < deadline and attempt < 3:
        attempt += 1
        for model in models:
            left = deadline - time.time()
            if left <= 5:
                break
            try:
                async with _sem(provider):
                    res = await _cli_once(provider, model, system, user, min(timeout_s, left), json_mode)
                log.info("llm %s/%s ok %.1fs in=%d out=%d", provider, model, res.seconds, res.tokens_in, res.tokens_out)
                return res
            except _Quota as e:
                errors.append(f"{model}: quota {str(e)[:120]}")
                log.warning("llm %s/%s: usage limit: %s", provider, model, str(e)[:160])
                raise LlmError(f"{provider}: {errors[-1]}")
            except (_Transient, OSError) as e:
                errors.append(f"{model}: {str(e)[:160]}")
                log.info("llm %s/%s failed: %s", provider, model, errors[-1])
    raise LlmError(f"{provider}: no answer: {errors[-4:]}")

