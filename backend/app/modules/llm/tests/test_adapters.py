import json

import httpx
import pytest

from app.modules.llm.anthropic import AnthropicClient
from app.modules.llm.base import ChatMessage, Done, TextDelta, ToolCall, ToolCallEvent, ToolSpec
from app.modules.llm.gemini import GeminiClient
from app.modules.llm.openai_compat import OpenAICompatClient
from testing import FakeLLM, sse

TOOL = ToolSpec("mail_list", "list", {"type": "object", "properties": {"limit": {"type": "integer"}}})
HISTORY = [
    ChatMessage("user", "check mail"),
    ChatMessage("assistant", "", [ToolCall("c1", "mail_list", {"limit": 2}, {"thoughtSignature": "SIG"})]),
    ChatMessage("tool", "2 messages", tool_call_id="c1", name="mail_list"),
]


async def collect(client, **kw):
    return [e async for e in client.stream(model="m", messages=HISTORY, tools=[TOOL], **kw)]


def mk(cls, fake, kind, base="http://x.test", key="SECRET"):
    return cls(httpx.AsyncClient(transport=httpx.MockTransport(fake)), base, key, kind)


async def test_openai_stream_text_and_split_tool_call():
    fake = FakeLLM()
    fake.responses = [sse(
        {"choices": [{"delta": {"content": "Hel"}}]},
        {"choices": [{"delta": {"content": "lo"}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "t1", "function": {"name": "mail_list", "arguments": '{"lim'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'it": 3}'}}]}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"total_tokens": 9}}) + b"data: [DONE]\n\n"]
    events = await collect(mk(OpenAICompatClient, fake, "openai"), max_tokens=100, temperature=0.2)
    text = "".join(e.text for e in events if isinstance(e, TextDelta))
    calls = [e.call for e in events if isinstance(e, ToolCallEvent)]
    assert text == "Hello"
    assert calls[0].id == "t1" and calls[0].arguments == {"limit": 3}
    assert isinstance(events[-1], Done) and events[-1].usage["total_tokens"] == 9
    req = fake.last_json()
    assert req["max_completion_tokens"] == 100 and "max_tokens" not in req  # OpenAI-specific param
    assert req["temperature"] == 0.2
    assert req["messages"][1]["tool_calls"][0]["function"]["arguments"] == '{"limit": 2}'
    assert req["messages"][2] == {"role": "tool", "tool_call_id": "c1", "content": "2 messages"}
    assert fake.requests[0].headers["authorization"] == "Bearer SECRET"


async def test_non_openai_uses_max_tokens_and_omits_temperature():
    fake = FakeLLM()
    await collect(mk(OpenAICompatClient, fake, "ollama"), max_tokens=50)
    req = fake.last_json()
    assert req["max_tokens"] == 50 and "temperature" not in req


async def test_anthropic_conversion_and_stream():
    fake = FakeLLM()
    fake.responses = [sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi"}},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "tu1", "name": "mail_list"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"limit"'}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": ": 4}"}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 7}})]
    events = await collect(mk(AnthropicClient, fake, "anthropic"), system="sys")
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "Hi"
    assert [e.call.arguments for e in events if isinstance(e, ToolCallEvent)] == [{"limit": 4}]
    assert events[-1].stop_reason == "tool_use" and events[-1].usage["output_tokens"] == 7
    req = fake.last_json()
    assert req["system"] == "sys" and req["max_tokens"] == 4096
    assert req["tools"][0]["input_schema"]["type"] == "object"
    assert req["messages"][1]["content"] == [{"type": "tool_use", "id": "c1", "name": "mail_list", "input": {"limit": 2}}]
    assert req["messages"][2] == {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "2 messages"}]}
    h = fake.requests[0].headers
    assert h["x-api-key"] == "SECRET" and h["anthropic-version"]


def test_anthropic_merges_parallel_tool_results():
    msgs = [ChatMessage("user", "x"),
            ChatMessage("assistant", "", [ToolCall("a", "t", {}), ToolCall("b", "t", {})]),
            ChatMessage("tool", "ra", tool_call_id="a"), ChatMessage("tool", "rb", tool_call_id="b")]
    out = AnthropicClient.convert_messages(msgs)
    assert len(out) == 3 and len(out[2]["content"]) == 2


async def test_gemini_thought_signature_roundtrip_and_stream():
    fake = FakeLLM()
    fake.responses = [sse({"candidates": [{"content": {"parts": [
        {"text": "thinking...", "thought": True}, {"text": "Done"},
        {"functionCall": {"name": "mail_list", "args": {"limit": 1}}, "thoughtSignature": "NEWSIG"}]},
        "finishReason": "STOP"}], "usageMetadata": {"totalTokenCount": 3}})]
    events = await collect(mk(GeminiClient, fake, "gemini", "http://x.test/v1beta"), system="s")
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "Done"  # thought text hidden
    call = [e.call for e in events if isinstance(e, ToolCallEvent)][0]
    assert call.extra == {"thoughtSignature": "NEWSIG"}
    req = fake.requests[0]
    assert req.url.path == "/v1beta/models/m:streamGenerateContent" and req.url.params["alt"] == "sse"
    assert req.headers["x-goog-api-key"] == "SECRET" and "SECRET" not in str(req.url)
    body = json.loads(req.content)
    assert body["systemInstruction"]["parts"][0]["text"] == "s"
    model_turn = body["contents"][1]
    assert model_turn["role"] == "model" and model_turn["parts"][0]["thoughtSignature"] == "SIG"
    assert body["contents"][2]["parts"][0]["functionResponse"]["name"] == "mail_list"


async def test_http_error_is_reported_without_key():
    def boom(req):
        return httpx.Response(401, json={"error": "bad key"})
    c = mk(OpenAICompatClient, boom, "openai", key="sk-TOPSECRET")
    from app.modules.llm.base import LLMError
    with pytest.raises(LLMError) as ei:
        await collect(c)
    assert "401" in str(ei.value) and "TOPSECRET" not in str(ei.value)


def test_gemini_model_id_normalisation():
    from app.modules.llm.base import LLMError
    from app.modules.llm.gemini import gemini_model_id
    assert gemini_model_id("Gemini 2.5 Flash") == "gemini-2.5-flash"
    assert gemini_model_id(" models/gemini-2.5-pro ") == "gemini-2.5-pro"
    for bad in ("", "models/", "a/b", "x?y"):
        with pytest.raises(LLMError):
            gemini_model_id(bad)


async def test_gemini_list_models_keeps_chat_models_newest_first():
    def gen(*names, methods=("generateContent",)):
        return [{"name": f"models/{n}", "supportedGenerationMethods": list(methods)} for n in names]
    payload = {"models": gen("lyria-4", "gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.1-pro-preview",
                             "gemini-flash-latest", "gemini-3-pro-image", "gemini-3.8-flash-tts", "gemma-4-31b-it")
               + gen("gemini-embedding-001", methods=("embedContent",))}
    fake = lambda req: httpx.Response(200, json=payload)  # noqa: E731
    out = await mk(GeminiClient, fake, "gemini", "http://x.test/v1beta").list_models()
    assert out == ["gemini-flash-latest", "gemma-4-31b-it", "gemini-3.8-flash", "gemini-3.5-flash-lite",
                   "gemini-3.1-pro-preview", "gemini-2.5-flash"]
