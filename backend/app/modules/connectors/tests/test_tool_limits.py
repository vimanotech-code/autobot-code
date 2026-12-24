"""H2: a bounded number of tools per turn; filters run before the limit; nothing outside the offer can run."""
import json

from app.modules.connectors.tests.mcp_fakes import FakeMCP, add, install, tool
from testing import events, final, tool_call


def offered(llm):
    return [t["function"]["name"] for t in json.loads(llm.requests[-1].content).get("tools", [])]


def system(llm):
    return json.loads(llm.requests[-1].content)["messages"][0]["content"]


def servers(client, llm, n_servers=3, n_tools=30, **body):
    srvs = [FakeMCP([tool(f"t{i}") for i in range(n_tools)], name=f"s{k}") for k in range(n_servers)]
    install(client, llm, *srvs)
    conns = [add(client, s, default_policy="auto", **body) for s in srvs]
    return srvs, conns


def set_limit(client, n):
    s = client.get("/api/settings/agent").json()
    assert client.put("/api/settings/agent", json={**s, "max_connector_tools": n}).status_code == 200


def test_default_limit_bounds_connector_tools_and_names_the_rest(client, provider, llm):
    servers(client, llm)
    client.post("/api/chat", json={"content": "hi"})
    names = offered(llm)
    assert len(names) == 40 and names[:3] == ["s0__t0", "s0__t1", "s0__t2"]  # deterministic order
    assert "TOOL LIMIT: 50 connector tools are not available" in system(llm)


def test_configured_limit_and_zero(client, provider, llm):
    servers(client, llm, 2, 10)
    set_limit(client, 5)
    client.post("/api/chat", json={"content": "hi"})
    assert len(offered(llm)) == 5
    set_limit(client, 0)
    client.post("/api/chat", json={"content": "hi"})
    assert offered(llm) == [] and "CONNECTOR RULES" not in system(llm)
    assert client.put("/api/settings/agent", json={**client.get("/api/settings/agent").json(),
                                                   "max_connector_tools": 500}).status_code == 422


def test_total_never_exceeds_the_provider_limit_and_builtins_stay(client, provider, llm, mail):
    servers(client, llm, 5, 40)
    set_limit(client, 128)
    client.post("/api/chat", json={"content": "hi"})
    names = offered(llm)
    assert len(names) == 128 and {"mail_list", "mail_read", "mail_send"} <= set(names)


def test_off_disabled_and_blocked_tools_never_count_or_show(client, provider, llm):
    srv = FakeMCP([tool("a"), tool("b"), tool("bad", {"type": "string"}), tool("c")], name="one")
    off = FakeMCP([tool("x")], name="two")
    install(client, llm, srv, off)
    c = add(client, srv, default_policy="auto")
    c2 = add(client, off, default_policy="auto")
    client.put(f"/api/connectors/{c['id']}/policy", json={"tool_policy": {"a": "off"}})
    client.put(f"/api/connectors/{c2['id']}", json={"name": "two", "transport": "http", "url": off.url,
                                                    "enabled": False, "default_policy": "auto"})
    set_limit(client, 2)
    client.post("/api/chat", json={"content": "hi"})
    assert offered(llm) == ["one__b", "one__c"] and "TOOL LIMIT" not in system(llm)


def test_tool_left_out_by_the_limit_cannot_run(client, provider, llm):
    srvs, _ = servers(client, llm, 1, 5)
    set_limit(client, 2)
    llm.responses = [tool_call("s0__t4", {}), final("ok")]
    evs = events(client.post("/api/chat", json={"content": "go"}))
    res = [e["content"] for e in evs if e["type"] == "tool_result"][0]
    assert "not available in this turn" in res and srvs[0].calls == []
