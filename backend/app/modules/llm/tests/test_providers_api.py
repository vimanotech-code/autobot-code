import json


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


def test_refresh_models_all_providers(client, provider, monkeypatch):
    from app.modules.llm.base import LLMError
    from app.modules.llm.openai_compat import OpenAICompatClient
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
