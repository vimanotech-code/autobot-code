"""How a model runs here, for warnings about slow or overfull requests.

- estimate_tokens: a rough size of what is sent (system prompt, history, tool descriptions).
- ollama_runtime: for a loaded Ollama model, its working context and whether it runs on the CPU only (from /api/ps).
- read_speed / record_read_speed: how many prompt tokens per second this provider+model has handled before the
  first output, learned from earlier replies (it includes hidden "thinking" and queueing, so it is conservative).
Nothing here sends conversation content anywhere; Ollama is only asked which models it has loaded."""
from __future__ import annotations

import json
import time
from typing import Any

SPEED_KEY = "llm.speed"
_CACHE = "llm.runtime_cache"
CACHE_SECONDS = 60
CHARS_PER_TOKEN = 3.5  # tool schemas and JSON tokenize densely; measured ~3.6 against Ollama's own count


def estimate_tokens(system: str, messages: list, tools: list) -> int:
    chars = len(system or "")
    for m in messages:
        chars += len(m.content or "") + 8
        for c in getattr(m, "tool_calls", None) or []:
            chars += len(c.name) + len(json.dumps(c.arguments, ensure_ascii=False))
    for t in tools:
        chars += len(t.name) + len(t.description or "") + len(json.dumps(t.parameters, ensure_ascii=False)) + 20
    return int(chars / CHARS_PER_TOKEN)


async def ollama_runtime(ctx, provider, model: str) -> dict[str, Any]:
    """{"context": tokens, "cpu_only": bool} for a loaded Ollama model; {} when unknown (never raises)."""
    if provider.kind != "ollama" or not provider.base_url:
        return {}
    cache = ctx.state.setdefault(_CACHE, {})
    key = (provider.id, model)
    hit = cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    root = provider.base_url.rstrip("/")
    root = root[:-3] if root.endswith("/v1") else root
    info: dict[str, Any] = {}
    try:
        r = await ctx.http.get(f"{root}/api/ps", timeout=2)
        for m in (r.json().get("models") or []) if r.status_code == 200 else []:
            if model in (m.get("name"), m.get("model")):
                if isinstance(m.get("context_length"), int):
                    info["context"] = m["context_length"]
                if isinstance(m.get("size_vram"), int):
                    info["cpu_only"] = m["size_vram"] == 0
                break
    except Exception:  # Ollama unreachable or an older version: the warning is simply left out
        info = {}
    cache[key] = (time.monotonic(), info)
    return info


def _key(provider_id: int, model: str) -> str:
    return f"{provider_id}:{model}"


async def read_speed(ctx, provider_id: int, model: str) -> float | None:
    v = (await ctx.get_setting(SPEED_KEY)).get(_key(provider_id, model))
    return float(v) if isinstance(v, (int, float)) and v > 0 else None


async def record_read_speed(ctx, provider_id: int, model: str, tokens: int, seconds: float) -> None:
    """Blend a new measurement into the stored speed. Tiny prompts and instant replies say little and are skipped;
    a much slower sample (e.g. it waited behind another request) only nudges the estimate."""
    if tokens < 200 or seconds < 1:
        return
    speeds = await ctx.get_setting(SPEED_KEY)
    tps = tokens / seconds
    old = speeds.get(_key(provider_id, model))
    if isinstance(old, (int, float)) and old > 0:
        weight = 0.2 if tps < old / 3 else 0.5
        tps = old * (1 - weight) + tps * weight
    speeds[_key(provider_id, model)] = round(tps, 2)
    await ctx.set_setting(SPEED_KEY, speeds)


DEFAULT_FALLBACK_SECONDS = 60  # a provider's switch-over wait when it names a provider to switch to but no wait


def switch_wait(provider) -> int | None:
    """Seconds to wait for this provider's first output before switching to its fallback; None = never switch."""
    if not getattr(provider, "fallback_provider_id", None):
        return None
    return provider.fallback_after_seconds or DEFAULT_FALLBACK_SECONDS
