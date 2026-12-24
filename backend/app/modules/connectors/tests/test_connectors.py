"""MCP connectors: both transports, tool policies, the approval gate and untrusted-output wrapping."""
import json
import sys
from pathlib import Path

import httpx
import pytest

from testing import events, final, tool_call

SERVER = str(Path(__file__).with_name("fake_mcp_server.py"))


@pytest.fixture
def stdio(client, tmp_path_factory, monkeypatch):
    """A connected local (stdio) connector named 'fake'. Returns (connector json, note file)."""
    monkeypatch.setenv("AUTOBOT_TEST_PRIVATE", "secret")  # must NOT reach the server process
    # A user folder, NOT the app's data dir (tmp_path): the sandbox hides the data dir from local servers.
    notes = tmp_path_factory.mktemp("user-files") / "notes.txt"
    r = client.post("/api/connectors", json={"name": "fake", "transport": "stdio", "command": sys.executable,
                                             "args": ["-I", SERVER], "env": {"NOTE_FILE": str(notes)}})
    assert r.status_code == 201, r.text
    return r.json(), notes


def tools_sent(llm, i=-1):
    return {t["function"]["name"]: t["function"] for t in json.loads(llm.requests[i].content).get("tools", [])}


def test_stdio_connector_lists_all_pages_and_hides_secrets(client, stdio):
    c, _ = stdio
    assert c["last_error"] is None and c["server_info"]["name"] == "fake"
    assert [t["name"] for t in c["tools"]] == ["echo", "add_note", "has_env", "fail", "crash"]
    assert c["tools"][0]["model_name"] == "fake__echo" and c["tools"][0]["read_only"] is True
    assert c["env_names"] == ["NOTE_FILE"] and "notes.txt" not in json.dumps(client.get("/api/connectors").json())


def test_auto_tool_runs_and_output_is_untrusted(client, provider, llm, stdio):
    client.put(f"/api/connectors/{stdio[0]['id']}/policy", json={"tool_policy": {"echo": "auto", "add_note": "auto"}})
    llm.responses = [tool_call("fake__echo", {"text": "hi"}), final("done")]
    evs = events(client.post("/api/chat", json={"content": "echo hi"}))
    spec = tools_sent(llm, 0)["fake__echo"]
    assert "$schema" not in spec["parameters"] and "additionalProperties" not in spec["parameters"]
    assert "CONNECTOR RULES" in json.loads(llm.requests[0].content)["messages"][0]["content"]
    result = [e for e in evs if e["type"] == "tool_result"][0]["content"]
    assert result.startswith("<untrusted_tool>") and "echo: hi" in result and "[image content omitted]" in result

    llm.responses = [tool_call("fake__add_note", {"note": "x"}), final("ok")]
    content = json.loads(llm.requests[-1].content)["messages"][-1]["content"] if events(
        client.post("/api/chat", json={"content": "note"})) else ""
    assert content.count("</untrusted_tool>") == 1  # a tool cannot close the wrapper early


def test_ask_policy_needs_approval_before_running(client, provider, llm, stdio):
    _, notes = stdio  # default policy is "ask"
    llm.responses = [tool_call("fake__add_note", {"note": "buy milk"}), final("Waiting for you.")]
    evs = events(client.post("/api/chat", json={"content": "save a note"}))
    ap = [e for e in evs if e["type"] == "approval"][0]
    assert ap["action"] == "fake__add_note" and ap["payload"]["arguments"] == {"note": "buy milk"}
    assert not notes.exists()  # nothing ran
    r = client.post(f"/api/approvals/{ap['id']}/approve").json()
    assert r["status"] == "approved" and r["action"] == "connector_tool" and "saved" in r["result"]
    assert notes.read_text() == "buy milk\n"
    assert client.post(f"/api/approvals/{ap['id']}/approve").status_code == 409  # never twice


def test_rejected_tool_never_runs(client, provider, llm, stdio):
    _, notes = stdio
    llm.responses = [tool_call("fake__add_note", {"note": "x"}), final("pending")]
    ap = [e for e in events(client.post("/api/chat", json={"content": "x"})) if e["type"] == "approval"][0]
    assert client.post(f"/api/approvals/{ap['id']}/reject").json()["status"] == "rejected"
    assert not notes.exists()


def test_off_policy_and_disabled_connector_hide_tools(client, provider, llm, stdio):
    c, _ = stdio
    client.put(f"/api/connectors/{c['id']}/policy", json={"tool_policy": {"crash": "off"}})
    client.post("/api/chat", json={"content": "hi"})
    names = set(tools_sent(llm))
    assert "fake__echo" in names and "fake__crash" not in names
    body = {"name": "fake", "transport": "stdio", "command": sys.executable, "args": ["-I", SERVER], "enabled": False}
    assert client.put(f"/api/connectors/{c['id']}", json=body).status_code == 200
    client.post("/api/chat", json={"content": "hi"})
    assert "tools" not in json.loads(llm.requests[-1].content)


def test_server_gets_only_its_own_env_and_errors_are_reported(client, provider, llm, stdio):
    client.put(f"/api/connectors/{stdio[0]['id']}/policy", json={"default_policy": "auto"})
    llm.responses = [tool_call("fake__has_env", {"name": "AUTOBOT_TEST_PRIVATE"}, "a"),
                     tool_call("fake__has_env", {"name": "NOTE_FILE"}, "b"),
                     tool_call("fake__fail", {}, "c"), final("ok")]
    res = [e["content"] for e in events(client.post("/api/chat", json={"content": "x"})) if e["type"] == "tool_result"]
    assert "False" in res[0] and "True" in res[1]
    assert res[2].startswith("Error from the tool") and "it broke" in res[2]


def test_crashed_server_restarts_on_next_call(client, provider, llm, stdio):
    client.put(f"/api/connectors/{stdio[0]['id']}/policy", json={"default_policy": "auto"})
    llm.responses = [tool_call("fake__crash", {}, "a"), tool_call("fake__echo", {"text": "back"}, "b"), final("ok")]
    res = [e["content"] for e in events(client.post("/api/chat", json={"content": "x"})) if e["type"] == "tool_result"]
    assert "failed" in res[0] and "exit code 3" in res[0]
    assert "echo: back" in res[1]


def test_bad_command_is_reported_not_raised(client):
    r = client.post("/api/connectors", json={"name": "nope", "transport": "stdio", "command": "/no/such/binary"})
    assert r.status_code == 201 and "command not found" in r.json()["last_error"] and r.json()["tools"] == []


def test_validation(client):
    assert client.post("/api/connectors", json={"name": "Bad Name", "transport": "stdio", "command": "x"}).status_code == 422
    assert client.post("/api/connectors", json={"name": "a", "transport": "http", "url": "ftp://x"}).status_code == 422
    assert client.post("/api/connectors", json={"name": "a", "transport": "stdio", "command": "x",
                                                "env": {"BAD-NAME": "1"}}).status_code == 422


class FakeHttpMCP:
    """Streamable HTTP server: JSON for initialize, an SSE stream for the rest; requires its session id."""

    def __init__(self):
        self.seen: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.seen.append(req)
        if req.headers.get("authorization") != "Bearer tok":
            return httpx.Response(401)
        if req.method == "DELETE":
            return httpx.Response(200)
        msg = json.loads(req.content)
        if msg["method"] == "initialize":
            return httpx.Response(200, headers={"mcp-session-id": "s1"}, json={"jsonrpc": "2.0", "id": msg["id"], "result": {
                "protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "remote"}}})
        if req.headers.get("mcp-session-id") != "s1":
            return httpx.Response(400)
        if "id" not in msg:
            return httpx.Response(202)
        if msg["method"] == "tools/list":
            result = {"tools": [{"name": "lookup", "description": "Look up", "inputSchema": {
                "type": "object", "properties": {"q": {"type": "string"}}}}]}
        else:
            result = {"content": [{"type": "text", "text": f"found {msg['params']['arguments']['q']}"}]}
        body = (f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'method': 'notifications/progress'})}\n\n"
                f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': result})}\n\n")
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def test_http_connector_with_headers_and_sse(client, provider, llm):
    mcp = FakeHttpMCP()
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: mcp(r) if r.url.host == "mcp.test" else llm(r)))
    bad = client.post("/api/connectors", json={"name": "remote", "transport": "http", "url": "https://mcp.test/mcp"})
    assert "401" in bad.json()["last_error"]
    cid = bad.json()["id"]
    body = {"name": "remote", "transport": "http", "url": "https://mcp.test/mcp",
            "headers": {"Authorization": "Bearer tok"}, "default_policy": "auto"}
    c = client.put(f"/api/connectors/{cid}", json=body).json()
    assert c["last_error"] is None and c["header_names"] == ["Authorization"] and "tok" not in json.dumps(c)
    llm.responses = [tool_call("remote__lookup", {"q": "cats"}), final("ok")]
    res = [e for e in events(client.post("/api/chat", json={"content": "x"})) if e["type"] == "tool_result"][0]
    assert "found cats" in res["content"]
    assert mcp.seen[-1].headers["mcp-protocol-version"] == "2025-06-18"
    # Saving without headers keeps the stored ones.
    body.pop("headers")
    assert client.put(f"/api/connectors/{cid}", json=body).json()["last_error"] is None
    assert client.delete(f"/api/connectors/{cid}").status_code == 204
    assert client.get("/api/connectors").json() == []
