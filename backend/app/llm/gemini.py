"""Google Gemini (Generative Language API) native streaming + function calling."""
from __future__ import annotations

import json
import re
import uuid
from typing import AsyncIterator

import httpx

from .base import (ChatMessage, Done, Event, LLMClient, LLMError, TextDelta, ToolCall, ToolCallEvent,
                   iter_sse)


_MODEL_ID = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def gemini_model_id(model: str) -> str:
    """Accept 'models/x', and display names like 'Gemini 2.5 Flash' (-> 'gemini-2.5-flash')."""
    name = model.strip().removeprefix("models/").strip().lower()
    name = re.sub(r"\s+", "-", name)
    if not _MODEL_ID.match(name):
        raise LLMError(f"'{model}' is not a valid Gemini model id. Use e.g. 'gemini-2.5-flash' "
                       "(Settings > Providers > Fetch models lists the real ones).")
    return name


class GeminiClient(LLMClient):
    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.api_key or "", "content-type": "application/json"}

    @staticmethod
    def convert_messages(messages: list[ChatMessage]) -> list[dict]:
        out: list[dict] = []
        responses: list[dict] = []

        def flush():
            if responses:
                out.append({"role": "user", "parts": list(responses)})
                responses.clear()

        for m in messages:
            if m.role == "tool":
                responses.append({"functionResponse": {"name": m.name or "tool",
                                                       "response": {"result": m.content}}})
                continue
            flush()
            if m.role == "user":
                out.append({"role": "user", "parts": [{"text": m.content}]})
            else:
                parts: list[dict] = []
                if m.content:
                    parts.append({"text": m.content})
                for c in m.tool_calls:
                    part = {"functionCall": {"name": c.name, "args": c.arguments}}
                    # Gemini 3+ requires the thought signature to be returned with the call.
                    part.update(c.extra)
                    parts.append(part)
                out.append({"role": "model", "parts": parts or [{"text": ""}]})
        flush()
        return out

    async def stream(self, *, model, messages, system=None, tools=None, temperature=None,
                     max_tokens=None) -> AsyncIterator[Event]:
        body: dict = {"contents": self.convert_messages(messages)}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            decls = []
            for t in tools:
                d = {"name": t.name, "description": t.description}
                if t.parameters.get("properties"):
                    d["parameters"] = t.parameters
                decls.append(d)
            body["tools"] = [{"functionDeclarations": decls}]
        gen: dict = {}
        if temperature is not None:
            gen["temperature"] = temperature
        if max_tokens:
            gen["maxOutputTokens"] = max_tokens
        if gen:
            body["generationConfig"] = gen

        finish: str | None = None
        usage: dict = {}
        name = gemini_model_id(model)
        try:
            async with self.http.stream("POST", f"{self.base_url}/models/{name}:streamGenerateContent",
                                        params={"alt": "sse"}, headers=self._headers(), json=body) as resp:
                await self._raise_for_status(resp)
                async for _, data in iter_sse(resp):
                    d = json.loads(data)
                    if d.get("usageMetadata"):
                        usage = d["usageMetadata"]
                    for cand in d.get("candidates") or []:
                        for part in (cand.get("content") or {}).get("parts") or []:
                            if "functionCall" in part:
                                fc = part["functionCall"]
                                extra = {k: part[k] for k in ("thoughtSignature",) if k in part}
                                yield ToolCallEvent(ToolCall(f"call_{uuid.uuid4().hex[:16]}", fc["name"],
                                                             fc.get("args") or {}, extra))
                            elif part.get("text") and not part.get("thought"):
                                yield TextDelta(part["text"])
                        finish = cand.get("finishReason") or finish
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            raise self._wrap(exc) from exc
        yield Done(finish, usage)

    async def list_models(self) -> list[str]:
        try:
            r = await self.http.get(f"{self.base_url}/models", params={"pageSize": 1000},
                                    headers=self._headers())
        except httpx.HTTPError as exc:
            raise self._wrap(exc) from exc
        if r.status_code >= 400:
            raise LLMError(f"gemini returned HTTP {r.status_code}: {r.text[:300]}")
        names = [m["name"].removeprefix("models/") for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        chat = [n for n in names if not _NON_CHAT.search(n)]
        return sorted(chat or names, key=_rank)


# Music, speech, image, live-audio, embedding and agent-only models share the list but can't chat.
_NON_CHAT = re.compile(r"tts|image|lyria|transcribe|audio|live|embedding|robotics|computer-use|nano-banana"
                       r"|^aqa$|antigravity|deep-research|genie|decision|omni", re.I)


def _rank(name: str):
    """Aliases like *-latest first, then highest version, then pro > flash > flash-lite."""
    m = re.search(r"(\d+(?:\.\d+)?)", name)
    version = float(m.group(1)) if m else 0.0
    tier = 0 if "pro" in name else 1 if "lite" not in name and "flash" in name else 2 if "lite" in name else 3
    return (0 if name.endswith("-latest") else 1, -version, tier, name)
