"""OpenAI Chat Completions wire format: OpenAI, xAI, OpenRouter, Ollama (/v1) and any compatible server."""
from __future__ import annotations

import json
import re
import uuid
from typing import AsyncIterator

import httpx

from .base import (ChatMessage, Done, Event, LLMClient, LLMError, TextDelta, ToolCall, ToolCallEvent,
                   ToolSpec, iter_sse, safe_json)


_NON_CHAT = re.compile(r"embedding|whisper|tts|dall-e|moderation|image|audio|transcribe|realtime|davinci|babbage|search", re.I)


class OpenAICompatClient(LLMClient):
    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        if self.kind == "openrouter":
            h["X-Title"] = "Autobot"
        return h

    @staticmethod
    def convert_messages(messages: list[ChatMessage], system: str | None) -> list[dict]:
        out: list[dict] = []
        if system:
            out.append({"role": "system", "content": system})
        for m in messages:
            if m.role == "user":
                out.append({"role": "user", "content": m.content})
            elif m.role == "assistant":
                msg: dict = {"role": "assistant", "content": m.content or None}
                if m.tool_calls:
                    msg["tool_calls"] = [
                        {"id": c.id, "type": "function",
                         "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                        for c in m.tool_calls
                    ]
                out.append(msg)
            else:
                out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
        return out

    async def stream(self, *, model, messages, system=None, tools=None, temperature=None,
                     max_tokens=None) -> AsyncIterator[Event]:
        body: dict = {
            "model": model,
            "messages": self.convert_messages(messages, system),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            body["tools"] = [{"type": "function", "function": {
                "name": t.name, "description": t.description, "parameters": t.parameters}} for t in tools]
        if temperature is not None:
            body["temperature"] = temperature
        if max_tokens:
            # OpenAI's newer models reject max_tokens; everyone else still expects it.
            body["max_completion_tokens" if self.kind == "openai" else "max_tokens"] = max_tokens

        pending: dict[int, dict] = {}
        finish: str | None = None
        usage: dict = {}
        try:
            async with self.http.stream("POST", f"{self.base_url}/chat/completions",
                                        headers=self._headers(), json=body) as resp:
                await self._raise_for_status(resp)
                async for _, data in iter_sse(resp):
                    if data.strip() == "[DONE]":
                        break
                    chunk = json.loads(data)
                    if chunk.get("error"):
                        raise LLMError(str(chunk["error"])[:600])
                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            yield TextDelta(delta["content"])
                        for pos, tc in enumerate(delta.get("tool_calls") or []):
                            idx = tc.get("index", pos)
                            slot = pending.setdefault(idx, {"id": None, "name": "", "args": ""})
                            slot["id"] = tc.get("id") or slot["id"]
                            fn = tc.get("function") or {}
                            slot["name"] += fn.get("name") or ""
                            a = fn.get("arguments")
                            slot["args"] += a if isinstance(a, str) else json.dumps(a or {})
                        finish = choice.get("finish_reason") or finish
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            raise self._wrap(exc) from exc

        for idx in sorted(pending):
            s = pending[idx]
            if s["name"]:
                yield ToolCallEvent(ToolCall(s["id"] or f"call_{uuid.uuid4().hex[:16]}",
                                             s["name"], safe_json(s["args"])))
        yield Done(finish, usage)

    async def list_models(self) -> list[str]:
        try:
            r = await self.http.get(f"{self.base_url}/models", headers=self._headers())
        except httpx.HTTPError as exc:
            raise self._wrap(exc) from exc
        if r.status_code >= 400:
            raise LLMError(f"{self.kind} returned HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        items = data.get("data") if isinstance(data, dict) else data
        items = [m for m in items or [] if isinstance(m, dict) and "id" in m]
        if self.kind == "openai":  # the OpenAI list also holds embeddings, TTS, image models, ...
            items = [m for m in items if not _NON_CHAT.search(m["id"])]
        # Newest first when the provider reports `created` (OpenAI, OpenRouter), else alphabetical.
        items.sort(key=lambda m: m["id"])
        items.sort(key=lambda m: m.get("created") or 0, reverse=True)
        return list(dict.fromkeys(m["id"] for m in items))
