"""LLM providers: adapters for OpenAI-compatible servers, Anthropic and Gemini, plus the provider admin API."""
from . import models  # noqa: F401  (registers the table)
from .router import router

routers = [router]


def register(ctx) -> None:
    pass
