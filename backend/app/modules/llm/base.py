"""Provider-neutral types and the streaming client interface."""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Literal

import httpx


class LLMError(Exception):
    """Provider call failed. The message never contains the API key."""


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    # Provider-specific data that must be echoed back (e.g. Gemini thoughtSignature).
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ChatMessage:
    role: Literal["user", "assistant", "tool"]
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None  # tool name when role == "tool"


@dataclass
class TextDelta:
    text: str


@dataclass
class ToolCallEvent:
    call: ToolCall


@dataclass
class Done:
    stop_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)


Event = TextDelta | ToolCallEvent | Done


async def iter_sse(resp: httpx.Response) -> AsyncIterator[tuple[str | None, str]]:
    """Yield (event, data) pairs from a Server-Sent-Events response."""
    event: str | None = None
    data: list[str] = []
    async for line in resp.aiter_lines():
        if line == "":
            if data:
                yield event, "\n".join(data)
            event, data = None, []
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        yield event, "\n".join(data)


def safe_json(s: str | None) -> dict:
    if not s:
        return {}
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else {"value": v}
    except json.JSONDecodeError:
        return {}


class LLMClient(ABC):
    def __init__(self, http: httpx.AsyncClient, base_url: str, api_key: str | None, kind: str):
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.kind = kind

    @abstractmethod
    def stream(
        self,
        *,
        model: str,
        messages: list[ChatMessage],
        system: str | None = None,
        tools: list[ToolSpec] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[Event]: ...

    @abstractmethod
    async def list_models(self) -> list[str]: ...

    async def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code < 400:
            return
        body = (await resp.aread()).decode("utf-8", "replace")[:600]
        msg = f"{self.kind} returned HTTP {resp.status_code}: {body}"
        if resp.status_code == 404 and "model" in body.lower():
            msg += await self._available_hint()
        raise LLMError(msg)

    async def _available_hint(self) -> str:
        """After a 'model not found', say what the server does have (e.g. Ollama needs the :tag)."""
        try:
            names = await self.list_models()
        except Exception:  # best effort only; never mask the original error
            return ""
        if not names:
            return "\n\nThis server reports no models" + (" - pull one first, e.g. `ollama pull llama3.2`." if self.kind == "ollama" else ".")
        shown = ", ".join(names[:12]) + (f" (+{len(names) - 12} more)" if len(names) > 12 else "")
        return f"\n\nAvailable models: {shown}. Pick one in Settings > LLM providers (names must match exactly, including any :tag)."

    def _wrap(self, exc: Exception) -> LLMError:
        if isinstance(exc, httpx.ConnectError):
            return LLMError(f"Cannot connect to {self.base_url} - is the server running / URL correct?")
        if isinstance(exc, httpx.TimeoutException):
            return LLMError(f"Timed out talking to {self.base_url}")
        return LLMError(f"{type(exc).__name__}: {exc}")
