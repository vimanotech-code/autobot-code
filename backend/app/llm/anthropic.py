"""Anthropic Messages API (native streaming + tool use)."""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

from .base import (ChatMessage, Done, Event, LLMClient, LLMError, TextDelta, ToolCall, ToolCallEvent,
                   iter_sse, safe_json)

API_VERSION = "2023-06-01"


class AnthropicClient(LLMClient):
    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key or "", "anthropic-version": API_VERSION,
                "content-type": "application/json"}

    @staticmethod
    def convert_messages(messages: list[ChatMessage]) -> list[dict]:
        out: list[dict] = []
        tool_results: list[dict] = []

        def flush():
            if tool_results:
                out.append({"role": "user", "content": list(tool_results)})
                tool_results.clear()

        for m in messages:
            if m.role == "tool":
                # All results answering one assistant turn must share a single user message.
                tool_results.append({"type": "tool_result", "tool_use_id": m.tool_call_id,
                                     "content": m.content})
                continue
            flush()
            if m.role == "user":
                out.append({"role": "user", "content": m.content})
            else:
                blocks: list[dict] = []
                if m.content:
                    blocks.append({"type": "text", "text": m.content})
                for c in m.tool_calls:
                    blocks.append({"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments})
                out.append({"role": "assistant", "content": blocks or m.content})
        flush()
        return out

    async def stream(self, *, model, messages, system=None, tools=None, temperature=None,
                     max_tokens=None) -> AsyncIterator[Event]:
        body: dict = {"model": model, "max_tokens": max_tokens or 4096, "stream": True,
                      "messages": self.convert_messages(messages)}
        if system:
            body["system"] = system
        if tools:
            body["tools"] = [{"name": t.name, "description": t.description, "input_schema": t.parameters}
                             for t in tools]
        if temperature is not None:
            body["temperature"] = temperature

        blocks: dict[int, dict] = {}
        stop: str | None = None
        usage: dict = {}
        try:
            async with self.http.stream("POST", f"{self.base_url}/v1/messages",
                                        headers=self._headers(), json=body) as resp:
                await self._raise_for_status(resp)
                async for event, data in iter_sse(resp):
                    d = json.loads(data)
                    t = d.get("type") or event
                    if t == "error":
                        raise LLMError(str(d.get("error"))[:600])
                    if t == "message_start":
                        usage.update(d["message"].get("usage") or {})
                    elif t == "content_block_start":
                        cb = d["content_block"]
                        blocks[d["index"]] = {"type": cb["type"], "id": cb.get("id"),
                                              "name": cb.get("name"), "json": ""}
                    elif t == "content_block_delta":
                        delta = d["delta"]
                        if delta["type"] == "text_delta":
                            yield TextDelta(delta["text"])
                        elif delta["type"] == "input_json_delta":
                            blocks[d["index"]]["json"] += delta.get("partial_json", "")
                    elif t == "content_block_stop":
                        b = blocks.get(d["index"])
                        if b and b["type"] == "tool_use":
                            yield ToolCallEvent(ToolCall(b["id"], b["name"], safe_json(b["json"])))
                    elif t == "message_delta":
                        stop = d["delta"].get("stop_reason") or stop
                        usage.update(d.get("usage") or {})
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            raise self._wrap(exc) from exc
        yield Done(stop, usage)

    async def list_models(self) -> list[str]:
        try:
            r = await self.http.get(f"{self.base_url}/v1/models", params={"limit": 1000},
                                    headers=self._headers())
        except httpx.HTTPError as exc:
            raise self._wrap(exc) from exc
        if r.status_code >= 400:
            raise LLMError(f"anthropic returned HTTP {r.status_code}: {r.text[:300]}")
        return list(dict.fromkeys(m["id"] for m in r.json().get("data", [])))  # API order = newest first
