"""Catalog of supported provider kinds and a factory for clients."""
from __future__ import annotations

import httpx

from ..models import Provider
from .anthropic import AnthropicClient
from .base import LLMClient
from .gemini import GeminiClient
from .openai_compat import OpenAICompatClient

# base URLs are defaults the user can override (e.g. remote Ollama, Azure, a LiteLLM proxy).
PROVIDER_KINDS: dict[str, dict] = {
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "needs_key": True},
    "anthropic": {"label": "Anthropic Claude", "base_url": "https://api.anthropic.com", "needs_key": True},
    "gemini": {"label": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta",
               "needs_key": True},
    "xai": {"label": "xAI Grok", "base_url": "https://api.x.ai/v1", "needs_key": True},
    "openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "needs_key": True},
    "ollama": {"label": "Ollama (local)", "base_url": "http://localhost:11434/v1", "needs_key": False},
    "custom": {"label": "Custom OpenAI-compatible", "base_url": "", "needs_key": False},
}


def build_client(http: httpx.AsyncClient, provider: Provider, api_key: str | None) -> LLMClient:
    spec = PROVIDER_KINDS.get(provider.kind)
    if not spec:
        raise ValueError(f"Unknown provider kind: {provider.kind}")
    base = provider.base_url or spec["base_url"]
    if not base:
        raise ValueError("This provider needs a base URL")
    if provider.kind == "anthropic":
        return AnthropicClient(http, base, api_key, provider.kind)
    if provider.kind == "gemini":
        return GeminiClient(http, base, api_key, provider.kind)
    return OpenAICompatClient(http, base, api_key, provider.kind)
