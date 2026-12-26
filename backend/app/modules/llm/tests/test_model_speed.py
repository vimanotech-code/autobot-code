"""Per-provider tool limit and the information behind the slow-model warning."""
import json
import sqlite3

import httpx
from fastapi.testclient import TestClient

from app.kernel.config import Settings
from app.main import create_app
from app.modules.connectors.tests.mcp_fakes import FakeMCP, add, install, tool
from app.modules.llm.base import ChatMessage, ToolSpec
from app.modules.llm.runtime import estimate_tokens, ollama_runtime, read_speed, record_read_speed
from testing import H, TOKEN, events, final


def offered(llm):
    return [t["function"]["name"] for t in json.loads(llm.requests[-1].content).get("tools", [])]


def set_provider_limit(client, provider, n):
    r = client.put(f"/api/providers/{provider['id']}", json={**provider, "max_connector_tools": n})
    assert r.status_code == 200, r.text
    return r.json()


def test_provider_limit_is_saved_validated_and_optional(client, provider):
    assert provider["max_connector_tools"] is None  # default: the assistant setting decides
    assert set_provider_limit(client, provider, 5)["max_connector_tools"] == 5
    assert client.get("/api/providers").json()[0]["max_connector_tools"] == 5
    without = {k: v for k, v in provider.items() if k != "max_connector_tools"}
    assert client.put(f"/api/providers/{provider['id']}", json=without).json()["max_connector_tools"] == 5  # kept
    assert set_provider_limit(client, provider, None)["max_connector_tools"] is None  # explicit null clears
    for bad in (-1, 129):
        assert client.put(f"/api/providers/{provider['id']}", json={**provider, "max_connector_tools": bad}).status_code == 422


def test_provider_limit_lowers_the_tools_offered_and_the_lower_limit_wins(client, provider, llm):
    srv = FakeMCP([tool(f"t{i}") for i in range(10)])
    install(client, llm, srv)
    add(client, srv, default_policy="auto")
    client.post("/api/chat", json={"content": "hi"})
    assert len(offered(llm)) == 10  # no provider limit: assistant setting (40)
    set_provider_limit(client, provider, 3)
    client.post("/api/chat", json={"content": "hi"})
    assert offered(llm) == ["srv__t0", "srv__t1", "srv__t2"]
    system = json.loads(llm.requests[-1].content)["messages"][0]["content"]
    assert "TOOL LIMIT: 7 connector tools" in system and "Settings → Providers" in system
    s = client.get("/api/settings/agent").json()
    client.put("/api/settings/agent", json={**s, "max_connector_tools": 1})  # the assistant setting is lower now
    client.post("/api/chat", json={"content": "hi"})
    assert offered(llm) == ["srv__t0"]
    set_provider_limit(client, {**provider, "max_connector_tools": 3}, 0)
    client.post("/api/chat", json={"content": "hi"})
    assert offered(llm) == []


def test_old_database_gets_the_new_provider_column(tmp_path, llm):
    db = sqlite3.connect(tmp_path / "vrik.db")
    db.execute("CREATE TABLE providers (id INTEGER PRIMARY KEY, name VARCHAR(80) UNIQUE, kind VARCHAR(32), "
               "base_url VARCHAR(300), api_key_enc TEXT, default_model VARCHAR(200), enabled BOOLEAN, created_at DATETIME)")
    db.execute("INSERT INTO providers (name, kind, base_url, default_model, enabled) VALUES ('old', 'ollama', 'http://x/v1', 'm', 1)")
    db.commit()
    db.close()
    with TestClient(create_app(Settings(data_dir=tmp_path, admin_token=TOKEN, cors_origins=[]))) as c:
        c.headers.update(H)
        assert c.get("/api/providers").json()[0]["max_connector_tools"] is None


def test_step_reports_prompt_size_that_grows_with_tools(client, provider, llm):
    evs = events(client.post("/api/chat", json={"content": "hi"}))
    small = [e for e in evs if e["type"] == "step"][0]
    srv = FakeMCP([tool(f"t{i}", description="x" * 400) for i in range(10)])
    install(client, llm, srv)
    add(client, srv, default_policy="auto")
    big = [e for e in events(client.post("/api/chat", json={"content": "hi"})) if e["type"] == "step"][0]
    assert big["prompt_tokens"] > small["prompt_tokens"] + 1000
    assert small["eta_seconds"] is None and small["context"] is None  # nothing learned yet; Ollama has nothing loaded


def test_learned_speed_gives_an_expected_wait(client, provider, llm):
    client.portal.call(record_read_speed, client.ctx, provider["id"], "llama", 1100, 100.0)  # 11 tokens/s
    step = [e for e in events(client.post("/api/chat", json={"content": "hi"})) if e["type"] == "step"][0]
    assert step["eta_seconds"] == round(step["prompt_tokens"] / 11)


def test_speed_learning_ignores_tiny_samples_and_damps_outliers(client):
    ctx = client.ctx
    client.portal.call(record_read_speed, ctx, 1, "m", 50, 10.0)  # too small to say anything
    assert client.portal.call(read_speed, ctx, 1, "m") is None
    client.portal.call(record_read_speed, ctx, 1, "m", 1200, 100.0)  # 12 t/s
    client.portal.call(record_read_speed, ctx, 1, "m", 1200, 1200.0)  # 1 t/s: it waited behind another request
    assert 9 < client.portal.call(read_speed, ctx, 1, "m") < 10.5  # nudged, not replaced
    client.portal.call(record_read_speed, ctx, 1, "m", 2000, 100.0)  # 20 t/s: a normal change, blended evenly
    assert 14 < client.portal.call(read_speed, ctx, 1, "m") < 16


def test_ollama_runtime_reads_context_and_cpu_and_never_fails(client, provider):
    calls = []

    async def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200, json={"models": [{"name": "llama", "context_length": 16384, "size_vram": 0}]})
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    class P:
        id, kind, base_url = provider["id"], "ollama", "http://llm.test/v1"
    info = client.portal.call(ollama_runtime, client.ctx, P, "llama")
    assert info == {"context": 16384, "cpu_only": True} and calls == ["/api/ps"]
    client.portal.call(ollama_runtime, client.ctx, P, "llama")
    assert calls == ["/api/ps"]  # cached

    async def down(req):
        raise httpx.ConnectError("refused")
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(down))
    client.ctx.state.clear()
    assert client.portal.call(ollama_runtime, client.ctx, P, "llama") == {}

    class G:
        id, kind, base_url = 9, "gemini", "https://x"
    assert client.portal.call(ollama_runtime, client.ctx, G, "m") == {}  # only asked of Ollama


def test_estimate_counts_tools_and_history():
    base = estimate_tokens("sys", [ChatMessage("user", "hello")], [])
    more = estimate_tokens("sys", [ChatMessage("user", "hello")], [ToolSpec("t", "d" * 3500, {"type": "object"})])
    assert 990 < more - base < 1030
