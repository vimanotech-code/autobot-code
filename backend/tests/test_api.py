import json

from tests.conftest import sse


def events(resp):
    return [json.loads(l[6:]) for l in resp.text.splitlines() if l.startswith("data: ")]


def text(evs):
    return "".join(e["text"] for e in evs if e["type"] == "delta")


def test_admin_token_required(client):
    assert client.get("/api/health").status_code == 200
    for path in ["/api/providers", "/api/conversations", "/api/channels", "/api/mail", "/api/approvals"]:
        assert client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401, path
        assert client.get(path, headers={"Authorization": ""}).status_code == 401, path
    assert client.get("/api/providers").status_code == 200


def test_provider_secrets_never_returned_and_encrypted_at_rest(client, tmp_path):
    r = client.post("/api/providers", json={"name": "oa", "kind": "openai", "api_key": "sk-supersecret1234"})
    body = r.json()
    assert "api_key" not in body and "sk-supersecret1234" not in json.dumps(client.get("/api/providers").json())
    assert body["has_api_key"] and body["api_key_hint"].endswith("1234")
    assert b"sk-supersecret1234" not in (tmp_path / "autobot.db").read_bytes()
    # omitted key keeps the stored one; empty string clears it
    client.put(f"/api/providers/{body['id']}", json={"name": "oa", "kind": "openai"})
    assert client.get("/api/providers").json()[0]["has_api_key"]
    client.put(f"/api/providers/{body['id']}", json={"name": "oa", "kind": "openai", "api_key": ""})
    assert not client.get("/api/providers").json()[0]["has_api_key"]


def test_provider_models_and_kinds(client, provider):
    kinds = {k["kind"] for k in client.get("/api/provider-kinds").json()}
    assert {"openai", "anthropic", "gemini", "xai", "openrouter", "ollama"} <= kinds
    assert client.get(f"/api/providers/{provider['id']}/models").json() == {"models": ["m-a", "m-b"]}
    assert client.post(f"/api/providers/{provider['id']}/test").json()["ok"]


def test_chat_streams_and_persists(client, provider, llm):
    llm.responses = [sse({"choices": [{"delta": {"content": "Hi "}}]}, {"choices": [{"delta": {"content": "there"}}]})]
    r = client.post("/api/chat", json={"content": "hello world", "provider_id": provider["id"], "model": "llama"})
    evs = events(r)
    assert evs[0]["type"] == "conversation" and text(evs) == "Hi there" and evs[-1]["type"] == "done"
    conv = client.get(f"/api/conversations/{evs[0]['id']}").json()
    assert conv["title"] == "hello world"
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
    assert llm.last_json()["model"] == "llama"
    # continue the same conversation: history is replayed
    llm.responses = [sse({"choices": [{"delta": {"content": "again"}}]})]
    client.post("/api/chat", json={"content": "second", "conversation_id": conv["id"]})
    assert [m["content"] for m in llm.last_json()["messages"] if m["role"] != "system"] == ["hello world", "Hi there", "second"]
    assert client.delete(f"/api/conversations/{conv['id']}").status_code == 204
    assert client.get(f"/api/conversations/{conv['id']}").status_code == 404


def test_chat_without_provider_reports_config_error(client):
    evs = events(client.post("/api/chat", json={"content": "hi"}))
    assert evs[-1]["type"] == "error" and "Providers" in evs[-1]["message"]


def test_provider_failure_surfaces_as_error_event(client, provider, llm, monkeypatch):
    import httpx
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500, text="upstream down")))
    evs = events(client.post("/api/chat", json={"content": "hi"}))
    assert evs[-1]["type"] == "error" and "500" in evs[-1]["message"]


def test_refresh_models_all_providers(client, provider, monkeypatch):
    from app.llm.base import LLMError
    from app.llm.openai_compat import OpenAICompatClient
    orig = OpenAICompatClient.list_models

    async def flaky(self):
        if self.kind == "openai":
            raise LLMError("openai returned HTTP 401")
        return await orig(self)
    monkeypatch.setattr(OpenAICompatClient, "list_models", flaky)
    client.post("/api/providers", json={"name": "bad", "kind": "openai"})
    client.post("/api/providers", json={"name": "off", "kind": "ollama", "enabled": False, "base_url": "http://llm.test/v1"})
    rows = {r["name"]: r for r in client.post("/api/providers/refresh-models").json()["providers"]}
    assert set(rows) == {"local", "bad"}  # disabled providers are skipped
    assert rows["local"]["ok"] and rows["local"]["models"] == ["m-a", "m-b"]
    assert rows["local"]["default_listed"] is False  # default 'llama' is not in the live list
    assert not rows["bad"]["ok"] and "401" in rows["bad"]["error"]  # one failure doesn't break the rest


def test_probe_models_from_unsaved_form(client, provider):
    ok = client.post("/api/providers/probe-models", json={"kind": "ollama", "base_url": "http://llm.test/v1"})
    assert ok.status_code == 200 and ok.json() == {"models": ["m-a", "m-b"]}
    # keyed kinds need a key; with provider_id the stored key is reused
    assert client.post("/api/providers/probe-models", json={"kind": "gemini"}).status_code == 422
    r = client.post("/api/providers", json={"name": "oa", "kind": "openai", "api_key": "sk-x", "base_url": "http://llm.test/v1"})
    again = client.post("/api/providers/probe-models", json={"kind": "openai", "base_url": "http://llm.test/v1", "provider_id": r.json()["id"]})
    assert again.status_code == 200 and "m-a" in again.json()["models"]
    assert client.post("/api/providers/probe-models", json={"kind": "nope"}).status_code == 422


def test_model_not_found_error_lists_available_models(client, provider, llm):
    llm.responses = [b'{"error":{"message":"model \'qwen2.5\' not found"}}']
    llm.status = 404
    evs = events(client.post("/api/chat", json={"content": "hi", "provider_id": provider["id"], "model": "qwen2.5"}))
    err = [e for e in evs if e["type"] == "error"][0]["message"]
    assert "not found" in err and "Available models: m-a, m-b" in err


def test_notify_pending_approval_needs_a_running_channel(client, provider, mail=None):
    import asyncio as _a
    from app.models import Approval

    async def add():
        async with client.ctx.sessionmaker() as db:
            a = Approval(conversation_id=1, action="mail_send", account_email="me@x.com", status="pending",
                         payload={"to": "b@x.com", "subject": "s", "body": "b"})
            db.add(a)
            await db.commit()
            return a.id
    aid = client.portal.call(add)
    r = client.post(f"/api/approvals/{aid}/notify")
    assert r.status_code == 409 and "No running channel" in r.json()["detail"]
    assert client.post("/api/approvals/999/notify").status_code == 404
