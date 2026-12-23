from testing import events, sse, text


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


def test_model_not_found_error_lists_available_models(client, provider, llm):
    llm.responses = [b'{"error":{"message":"model \'qwen2.5\' not found"}}']
    llm.status = 404
    evs = events(client.post("/api/chat", json={"content": "hi", "provider_id": provider["id"], "model": "qwen2.5"}))
    err = [e for e in evs if e["type"] == "error"][0]["message"]
    assert "not found" in err and "Available models: m-a, m-b" in err
