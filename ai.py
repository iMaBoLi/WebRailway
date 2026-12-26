"""Free and key-based AI providers with an OpenAI-compatible API: key pools and failover."""
import asyncio
import json
import re
import time
import uuid

import aiohttp

from railway import why


def _p(pid, name, base, model="", keyless=False, limit="Depends on your plan there", url="", chat=None, routes=()):
    return {"id": pid, "name": name, "base": base, "model": model, "keyless": keyless, "limit": limit,
            "url": url, "chat": chat, "routes": routes}


OVH = "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1/chat/completions"
# OpenAI's open-weight GPT models on services that answer without a key, as (model, url), tried in this order.
CHATGPT_FREE = (("gpt-oss-120b", OVH), ("gpt-oss-20b", OVH),
                ("openai-fast", "https://text.pollinations.ai/openai"),
                ("gpt-oss:20b", "https://api.llm7.io/v1/chat/completions"))

PROVIDERS = [
    _p("chatgpt-free", "ChatGPT Free (no key)", "", "gpt-oss-120b", True,
       "OpenAI's open GPT models, no key or credit; a few requests a minute, shared by everyone on this site",
       "https://openai.com/open-models/", routes=CHATGPT_FREE),
    _p("openai", "OpenAI", "https://api.openai.com/v1", "", limit="Paid: the API needs credit. Without credit use ChatGPT Free (no key)",
       url="https://platform.openai.com/api-keys"),
    _p("anthropic", "Anthropic Claude", "https://api.anthropic.com/v1", "", limit="Paid",
       url="https://console.anthropic.com/settings/keys"),
    _p("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "", limit="Free tier; daily quota resets at midnight Pacific time",
       url="https://aistudio.google.com/apikey"),
    _p("xai", "xAI Grok", "https://api.x.ai/v1", "", limit="Paid",
       url="https://console.x.ai"),
    _p("deepseek", "DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat", limit="Paid",
       url="https://platform.deepseek.com/api_keys"),
    _p("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "openrouter/free", limit="Free models: 20 requests/min, 50/day (1000/day after buying $10 of credit)",
       url="https://openrouter.ai/keys"),
    _p("groq", "Groq", "https://api.groq.com/openai/v1", "",
       url="https://console.groq.com/keys"),
    _p("cerebras", "Cerebras", "https://api.cerebras.ai/v1", "",
       url="https://cloud.cerebras.ai"),
    _p("mistral", "Mistral", "https://api.mistral.ai/v1", "",
       url="https://console.mistral.ai/api-keys"),
    _p("qwen", "Alibaba Qwen", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "qwen-plus",
       url="https://bailian.console.alibabacloud.com"),
    _p("moonshot", "Moonshot Kimi", "https://api.moonshot.ai/v1", "",
       url="https://platform.moonshot.ai"),
    _p("zai", "Z.ai GLM", "https://api.z.ai/api/paas/v4", "",
       url="https://z.ai"),
    _p("minimax", "MiniMax", "https://api.minimax.io/v1", "",
       url="https://platform.minimax.io"),
    _p("perplexity", "Perplexity", "https://api.perplexity.ai", "sonar", limit="Paid",
       url="https://www.perplexity.ai/settings/api"),
    _p("cohere", "Cohere", "https://api.cohere.ai/compatibility/v1", "",
       url="https://dashboard.cohere.com/api-keys"),
    _p("nvidia", "NVIDIA NIM", "https://integrate.api.nvidia.com/v1", "",
       url="https://build.nvidia.com"),
    _p("sambanova", "SambaNova", "https://api.sambanova.ai/v1", "",
       url="https://cloud.sambanova.ai"),
    _p("together", "Together AI", "https://api.together.xyz/v1", "",
       url="https://api.together.ai"),
    _p("fireworks", "Fireworks AI", "https://api.fireworks.ai/inference/v1", "",
       url="https://fireworks.ai"),
    _p("deepinfra", "DeepInfra", "https://api.deepinfra.com/v1/openai", "",
       url="https://deepinfra.com"),
    _p("huggingface", "Hugging Face", "https://router.huggingface.co/v1", "",
       url="https://huggingface.co/settings/tokens"),
    _p("siliconflow", "SiliconFlow", "https://api.siliconflow.com/v1", "",
       url="https://siliconflow.com"),
    _p("novita", "Novita AI", "https://api.novita.ai/v3/openai", "",
       url="https://novita.ai"),
    _p("hyperbolic", "Hyperbolic", "https://api.hyperbolic.xyz/v1", "",
       url="https://app.hyperbolic.ai"),
    _p("nebius", "Nebius", "https://api.studio.nebius.com/v1", "",
       url="https://studio.nebius.com"),
    _p("chutes", "Chutes", "https://llm.chutes.ai/v1", "",
       url="https://chutes.ai"),
    _p("scaleway", "Scaleway", "https://api.scaleway.ai/v1", "",
       url="https://console.scaleway.com"),
    _p("ai21", "AI21", "https://api.ai21.com/studio/v1", "jamba-large",
       url="https://studio.ai21.com"),
    _p("upstage", "Upstage Solar", "https://api.upstage.ai/v1", "solar-pro2",
       url="https://console.upstage.ai"),
    _p("vercel", "Vercel AI Gateway", "https://ai-gateway.vercel.sh/v1", "",
       url="https://vercel.com/ai-gateway"),
    _p("aimlapi", "AI/ML API", "https://api.aimlapi.com/v1", "",
       url="https://aimlapi.com"),
    _p("venice", "Venice", "https://api.venice.ai/api/v1", "",
       url="https://venice.ai"),
    _p("kilo", "Kilo (no key)", "https://api.kilo.ai/api/gateway", "kilo-auto/free", True,
       "Free models without a key; limit per IP not stated here", "https://kilo.ai"),
    _p("llm7", "LLM7 (no key)", "https://api.llm7.io/v1", "gpt-oss:20b", True,
       "Anonymous use; limit per IP not stated here", "https://llm7.io"),
    _p("pollinations", "Pollinations (no key)", "https://text.pollinations.ai", "openai-fast", True,
       "Anonymous use; limit per IP not stated here", "https://pollinations.ai",
       chat="https://text.pollinations.ai/openai"),
    _p("ovh", "OVHcloud (no key)", "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1", "gpt-oss-120b", True,
       "Anonymous: 2 requests/min per IP and model",
       "https://www.ovhcloud.com/en/public-cloud/ai-endpoints/"),
]
PREFERRED = ("coder", "gpt-oss-120b", "llama-3.3-70b", "deepseek", "qwen", "gpt-4.1", "sonnet", "flash",
             "large")
NOT_CHAT = re.compile(r"embed|guard|whisper|tts|rerank|image|audio|vision|moderation|ocr", re.I)


class AIError(Exception):
    pass


def providers(db):
    custom = [_p(c["id"], c["name"], c["base"], url=c["base"], limit="Your own provider")
              for c in db.get("AI_CUSTOM", [])]
    return custom + PROVIDERS


def config(db, pid):
    return {"enabled": True, "model": "", **db.get("AI_CONFIG", {}).get(pid, {})}


def set_config(db, pid, **fields):
    rows = db.get("AI_CONFIG", {})
    rows[pid] = {**rows.get(pid, {}), **fields}
    db.set("AI_CONFIG", rows)


def keys(db, pid):
    return db.get("AI_KEYS", {}).get(pid, [])


def set_keys(db, pid, rows):
    found = db.get("AI_KEYS", {})
    found[pid] = rows
    db.set("AI_KEYS", found)


def today():
    return time.strftime("%Y-%m-%d", time.gmtime())


def add_keys(db, pid, text, label=""):
    rows = keys(db, pid)
    known = {row["key"] for row in rows}
    new = [key for key in dict.fromkeys(text.split()) if key not in known]
    set_keys(db, pid, rows + [{"id": uuid.uuid4().hex[:8], "key": key, "label": label, "blocked_until": 0, "error": ""}
                              for key in new])
    return len(new)


def _state(db):
    return db.get("AI_STATE", {})


def _update_state(db, slot, **fields):
    rows = _state(db)
    rows[slot] = {**rows.get(slot, {}), **fields}
    db.set("AI_STATE", rows)


def blocked(db, provider, key):
    """(time until which this key of the provider is paused, last error)."""
    row = key if key else _state(db).get(provider["id"], {})
    return row.get("blocked_until", 0), row.get("error", "")


def block(db, provider, key, seconds, error):
    until = time.time() + seconds
    if key:
        set_keys(db, provider["id"], [{**row, "blocked_until": until, "error": error[:300]}
                                      if row["id"] == key["id"] else row for row in keys(db, provider["id"])])
    else:
        _update_state(db, provider["id"], blocked_until=until, error=error[:300])


def unblock(db, pid):
    _update_state(db, pid, blocked_until=0, error="")
    set_keys(db, pid, [{**row, "blocked_until": 0, "error": ""} for row in keys(db, pid)])


def slots(db, only=None):
    """Every (provider, key) that may be used, in the order to try them."""
    rows = [p for p in providers(db) if only in (None, p["id"])]
    rows.sort(key=lambda p: p["keyless"])  # with keys, then keyless
    for provider in rows:
        if not config(db, provider["id"])["enabled"]:
            continue
        for key in ([None] if provider["keyless"] else keys(db, provider["id"])):
            yield provider, key


def _session(key, seconds, provider=None):
    headers = {"User-Agent": "WebRailway"}
    if key:
        headers["Authorization"] = f"Bearer {key['key']}"
    if key and provider and provider["id"] == "anthropic":
        headers.update({"x-api-key": key["key"], "anthropic-version": "2023-06-01"})
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=seconds), headers=headers)


async def list_models(db, provider):
    if provider["routes"]:
        return [model for model, _ in provider["routes"]]
    key = next(iter(keys(db, provider["id"])), None)
    url = provider["base"] + "/models"
    async with _session(key, 30, provider) as session:
        async with session.get(url) as response:
            data = await response.json(content_type=None)
    rows = data.get("data", data.get("models", [])) if isinstance(data, dict) else data
    names = [str(row.get("id") or row.get("name")).removeprefix("models/") for row in rows
             if isinstance(row, dict)]
    return [name for name in names if not NOT_CHAT.search(name)]


async def model_of(db, provider):
    chosen = config(db, provider["id"])["model"] or provider["model"]
    if chosen:
        return chosen
    names = await list_models(db, provider)
    if not names:
        raise AIError("No model found; set one on the AIs page")
    found = next((name for want in PREFERRED for name in names if want in name.lower()), names[0])
    set_config(db, provider["id"], model=found)
    return found


def _pause(status, text, retry_after):
    """How long to leave a key alone after a failure."""
    if status in (401, 403):
        return 24 * 3600
    if status == 402 or re.search(r"per day|daily|quota|insufficient|credit", text, re.I):
        return 6 * 3600
    if status == 429:
        return int(retry_after) if str(retry_after or "").isdigit() else 65
    return 60 if status >= 500 or status == 0 else 600


def _count(db, provider, key, usage, headers):
    day, pid = today(), provider["id"]
    tokens = int((usage or {}).get("total_tokens") or 0)
    history = db.get("AI_USAGE", {})
    row = history.setdefault(day, {}).setdefault(pid, {"requests": 0, "tokens": 0})
    row["requests"] += 1
    row["tokens"] += tokens
    db.set("AI_USAGE", {d: history[d] for d in sorted(history)[-14:]})
    if key:
        set_keys(db, pid, [{**k, "requests": k.get("requests", 0) + 1, "tokens": k.get("tokens", 0) + tokens,
                            "blocked_until": 0, "error": ""} if k["id"] == key["id"] else k
                           for k in keys(db, pid)])
    left = {name.lower().removeprefix("x-ratelimit-remaining").strip("-") or "requests": value
            for name, value in headers.items() if name.lower().startswith("x-ratelimit-remaining")}
    _update_state(db, pid, day=day, remaining=left, blocked_until=0, error="")


async def _ask(db, provider, key, model, messages):
    """(answer, model that gave it). A provider with routes tries each, the chosen model first."""
    if not provider["routes"]:
        url = provider["chat"] or provider["base"] + "/chat/completions"
        return await _post(db, provider, key, url, model, messages), model
    for name, url in sorted(provider["routes"], key=lambda route: route[0] != model):
        try:
            return await _post(db, provider, key, url, name, messages), name
        except AIError as exc:
            error = exc
    error.pause = 60  # each route has its own limit: one of them is soon free again
    raise error


async def _post(db, provider, key, url, model, messages):
    try:
        async with _session(key, 180) as session:
            async with session.post(url, json={"model": model, "messages": messages}) as response:
                body = await response.text()
                status, headers = response.status, response.headers
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        error = AIError(why(exc))
        error.pause = _pause(0, "", None)
        raise error from exc
    try:
        data = json.loads(body)
        text = data["choices"][0]["message"]["content"] if status < 400 else None
    except (ValueError, LookupError, TypeError):
        data, text = {}, None
    if not text:
        error = AIError(f"HTTP {status}: {body[:300]}")
        error.pause = _pause(status, body, headers.get("Retry-After"))
        raise error
    _count(db, provider, key, data.get("usage"), headers)
    return text


async def complete(db, messages, only=None, note=lambda text, kind="info": None, model=""):
    """An answer from the first key (of one provider, or of any) that works. Returns (text, provider, model).

    A key that fails is paused and the next one takes over with the same messages.
    """
    chosen = model
    for attempt in range(2):
        soonest = None
        last = ""
        for provider, key in slots(db, only):
            until, error = blocked(db, provider, key)
            if until > time.time():
                last = f"{provider['name']}: {error}"
                soonest = min(soonest or until, until)
                continue
            label = provider["name"] + (f" (key …{key['key'][-4:]})" if key else "")
            try:
                model = chosen or await model_of(db, provider)
                note(f"Asking {label} · {model}")
                text, model = await _ask(db, provider, key, model, messages)
                return text, provider, model
            except Exception as exc:
                pause = getattr(exc, "pause", 60)
                block(db, provider, key, pause, why(exc))
                last = f"{provider['name']}: {why(exc)}"
                soonest = min(soonest or time.time() + pause, time.time() + pause)
                note(f"{label} failed, moving on: {why(exc)[:160]}", "warn")
        wait = (soonest or 0) - time.time()
        if attempt or not 0 < wait <= 90:
            break
        note(f"Every provider is busy, waiting {int(wait) + 1}s", "warn")
        await asyncio.sleep(wait + 1)
    raise AIError("No working key right now. Add a key or try again later in the free AI panel. " + last[:200])
